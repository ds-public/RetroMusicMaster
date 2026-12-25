"""専用の Python 環境を作り、ライブラリを導入する。setup.bat から呼び出す。

標準ライブラリだけで動かす。繰り返し実行でき、不足と版の違いだけを直す。
"""

import argparse
import hashlib
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "vendor"
ENVIRONMENT = ROOT / ".venv"
PYTHON = (
    ENVIRONMENT / "Scripts" / "python.exe"
    if sys.platform == "win32"
    else ENVIRONMENT / "bin" / "python"
)
MINIMUM_VERSION = (3, 12)

# setup.bat を実行した Python と同じ版の環境だけを使い続ける
VERSION_CHECK = f"import sys; sys.exit(sys.version_info[:2] != {sys.version_info[:2]})"
OGG_CHECK = (
    "import sys, soundfile;"
    "sys.exit('VORBIS' not in soundfile.available_subtypes('OGG'))"
)


class SetupError(Exception):
    """導入を続けられない問題。"""


def find_engine(folder: Path) -> Path:
    """ハッシュを照合した合成エンジンの wheel を返す。"""
    wheels = sorted(folder.glob("retro_synth-*.whl"))
    if len(wheels) != 1:
        raise SetupError(
            f"{folder} に合成エンジンの wheel が1つだけ必要です（現在は{len(wheels)}個）。"
        )
    wheel = wheels[0]
    try:
        lines = (folder / "SHA256SUMS").read_text(encoding="ascii").splitlines()
        expected = {name: digest for digest, name in (line.split() for line in lines)}
        actual = hashlib.sha256(wheel.read_bytes()).hexdigest()
    except (OSError, ValueError) as error:
        raise SetupError(f"合成エンジンのハッシュを確かめられません: {error}") from error
    if expected.get(wheel.name) != actual:
        raise SetupError(f"合成エンジンのハッシュが記録と違います: {wheel.name}")
    return wheel


def _succeeds(code: str) -> bool:
    try:
        completed = subprocess.run(
            [PYTHON, "-I", "-c", code],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return False
    return completed.returncode == 0


def _pip_install(*arguments: str | Path) -> bool:
    # 利用者のフォルダに、キャッシュを残さない
    options = ["--disable-pip-version-check", "--no-cache-dir"]
    command = [PYTHON, "-I", "-m", "pip", "install", *options]
    return subprocess.run([*command, *arguments], cwd=ROOT).returncode == 0


def _prepare_environment() -> None:
    if PYTHON.exists() and _succeeds(VERSION_CHECK):
        print("既存の専用環境を使います。")
        return
    # Python の更新や削除で、動かない、または版が違う環境は作り直す
    print("専用環境（.venv）を作ります。")
    venv.create(ENVIRONMENT, clear=ENVIRONMENT.exists(), with_pip=True)


def _install_required(engine: Path) -> bool:
    print("必須ライブラリを導入します。初回は数分かかる場合があります。")
    # 自作パッケージの登録に必要な setuptools は、先に導入した版を使う
    return (
        _pip_install("-r", "requirements.txt")
        and _pip_install("--no-deps", engine)
        and _pip_install("--no-deps", "--no-build-isolation", "-e", ".")
    )


def main() -> int:
    parser = argparse.ArgumentParser(prog="setup.bat")
    parser.add_argument("--dev", action="store_true", help="開発用ライブラリも導入する")
    options = parser.parse_args()
    # pip の表示と順番が入れ替わらないようにする
    sys.stdout.reconfigure(line_buffering=True)

    if sys.version_info < MINIMUM_VERSION:
        print("エラー: Python 3.12 以上が必要です。")
        return 1
    try:
        engine = find_engine(VENDOR)
        _prepare_environment()
    except SetupError as error:
        print(f"エラー: {error}")
        return 1
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"エラー: 専用環境を作れませんでした: {error}")
        return 1
    if not _install_required(engine):
        print("エラー: 必須ライブラリを導入できませんでした。")
        return 1
    if options.dev and not _pip_install("-r", "ai_temporary/requirements-dev.txt"):
        print("エラー: 開発用ライブラリを導入できませんでした。")
        return 1
    if not _pip_install("-r", "requirements-ogg.txt") or not _succeeds(OGG_CHECK):
        print("警告: soundfile を利用できません。Ogg は書き出せませんが、WAV と MIDI は使えます。")
    print("準備が完了しました。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
