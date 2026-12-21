"""バッチファイルの動作を確かめる。"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 専用")


def run(batch, *arguments, cwd=None):
    completed = subprocess.run([batch, *arguments], capture_output=True, cwd=cwd)
    return completed.returncode, json.loads(completed.stdout.decode("utf-8"))


def test_command_returns_json_and_exit_code():
    code, document = run(ROOT / "rmm.bat", "--version")
    assert (code, document["ok"]) == (0, True)
    code, document = run(ROOT / "rmm.bat", "--unknown")
    assert (code, document["ok"]) == (2, False)


def test_files_in_current_folder_are_not_loaded(tmp_path):
    # 作業フォルダに標準ライブラリと同名のファイルがあっても影響を受けないこと
    (tmp_path / "json.py").write_text("raise RuntimeError", encoding="utf-8")
    code, _ = run(ROOT / "rmm.bat", "--version", cwd=tmp_path)
    assert code == 0


def test_missing_environment_is_reported(tmp_path):
    folder = tmp_path / "空白 を含む"
    folder.mkdir()
    shutil.copy(ROOT / "rmm.bat", folder)
    code, document = run(folder / "rmm.bat", "--version")
    assert code == 4
    assert document["errors"][0]["code"] == "library_missing"
    assert "setup.bat" in document["errors"][0]["message"]


@pytest.mark.parametrize("path", sorted(ROOT.glob("*.bat")), ids=lambda p: p.name)
def test_batch_files_are_ascii_with_crlf(path):
    content = path.read_bytes()
    assert content.isascii()
    assert content.count(b"\n") == content.count(b"\r\n")


# PATH の Python と、専用環境の問題


def run_text(batch, path, *arguments):
    """PATH を差し替えて実行し、終了コード、標準出力、標準エラー出力を返す。"""
    completed = subprocess.run(
        [batch, *arguments],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        env=os.environ | {"PATH": str(path)},
    )
    # 画面の文字コードは環境で変わるため、英語の部分だけを調べる
    return completed.returncode, *(
        output.decode("ascii", "replace") for output in (completed.stdout, completed.stderr)
    )


@pytest.fixture
def broken(tmp_path):
    """作成に使った Python がなくなった専用環境を、空白と日本語を含む場所に作る。"""
    folder = tmp_path / "空白 を含む"
    scripts = folder / ".venv/Scripts"
    scripts.mkdir(parents=True)
    for name in ("python.exe", "pythonw.exe"):
        shutil.copy(ROOT / ".venv/Scripts" / name, scripts)
    (folder / ".venv/pyvenv.cfg").write_text(f"home = {tmp_path / 'removed'}\n", encoding="utf-8")
    for name in ("setup.bat", "rmm.bat", "rmm-gui.bat"):
        shutil.copy(ROOT / name, folder)
    return folder


def test_command_warns_without_python_on_path(tmp_path):
    code, output, errors = run_text(ROOT / "rmm.bat", tmp_path, "--version")
    # 専用環境が使えれば、警告だけで続ける。標準出力は JSON のまま保つ
    assert code == 0 and json.loads(output)["ok"]
    assert "WARNING: Python was not found on PATH" in errors


def test_command_is_silent_with_python_on_path(tmp_path):
    (tmp_path / "python.bat").write_bytes(b"@exit /b 0\r\n")
    code, output, errors = run_text(ROOT / "rmm.bat", tmp_path, "--version")
    assert (code, errors) == (0, "") and json.loads(output)["ok"]


def test_removed_python_is_reported(broken, tmp_path):
    python = tmp_path / "python.bat"
    python.write_bytes(b"@exit /b 0\r\n")
    code, output, errors = run_text(broken / "rmm.bat", tmp_path, "--version")
    assert code == 4
    assert json.loads(output)["errors"][0]["code"] == "library_missing"
    assert str(python) in errors and "setup.bat" in errors
    code, output, _ = run_text(broken / "rmm-gui.bat", tmp_path)
    assert code == 4
    assert str(python) in output and "setup.bat" in output


def test_setup_warns_without_usable_python(broken, tmp_path):
    code, output, _ = run_text(broken / "setup.bat", tmp_path)
    assert code == 1 and "WARNING: Python was not found on PATH" in output
    python = tmp_path / "python.bat"
    python.write_bytes(b"@exit /b 9009\r\n")
    code, output, _ = run_text(broken / "setup.bat", tmp_path)
    assert code == 1 and "could not be started" in output and str(python) in output
    # 起動はできるが、版の確認だけが失敗する Python
    python.write_bytes(b'@echo %* | "%SystemRoot%\\System32\\find.exe" "version_info" >nul && exit /b 1\r\n@exit /b 0\r\n')
    code, output, _ = run_text(broken / "setup.bat", tmp_path)
    assert code == 1 and "too old" in output
