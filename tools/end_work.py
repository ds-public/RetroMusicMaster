"""AI の応答が終わったときに、画面の操作を戻す。AI のアプリのフックから、end_work.bat を通して呼び出す。

使い方: end_work.py <AI の名前> <イベントの名前>

- AI のアプリごとに違う環境変数と作業フォルダには頼らず、このファイルの場所からツールを探す。
- 標準出力には何も書かない。Codex は、標準出力の文章を誤りとして扱う。
- 呼ばれた時刻と結果を、作業状態と同じフォルダの end_work.log に残す。動いていないことに気づけるようにする。
- 戻せなければ 1 を返す。2 は、AI の応答を続けさせる意味になるため使わない。
"""

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from retro_music_master import work
from retro_music_master.issues import IssueError

ROOT = Path(__file__).resolve().parents[1]
# 作曲で一緒に使う音色のツール。なければ何もしない
SOUND = ROOT.parent / "RetroSoundMaster"
LOG = "end_work.log"
MAXIMUM_LINES = 50
TIMEOUT = 15


def start_sound() -> subprocess.Popen | None:
    """RetroSoundMaster の作業も終える。導入していなければ None を返す。"""
    inside = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    python = SOUND / ".venv" / inside
    if not python.is_file():
        return None
    command = [str(python), "-I", "-X", "utf8", "-m", "retro_sound_master", "work", "end"]
    return subprocess.Popen(
        command,
        cwd=SOUND,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def end_music() -> str:
    """失敗した理由を返す。成功なら空とする。"""
    try:
        work.end()
    except (IssueError, OSError) as error:
        return str(error) or type(error).__name__
    return ""


def end_sound(process: subprocess.Popen) -> str:
    try:
        output, _ = process.communicate(timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        return f"{TIMEOUT} 秒以内に終わりませんでした"
    if process.returncode == 0:
        return ""
    text = " ".join(output.decode("utf-8", "replace").split())
    return f"終了コード {process.returncode} {text[:300]}"


def record(folder: Path, caller: str, tool: str, error: str) -> None:
    """新しい記録だけを残す。記録できなくても、操作を戻す処理は続ける。"""
    path = folder / LOG
    line = " ".join([datetime.now().isoformat(" ", "seconds"), caller, tool, error or "OK"])
    try:
        folder.mkdir(parents=True, exist_ok=True)
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []
        path.write_text("\n".join([*lines, line][-MAXIMUM_LINES:]) + "\n", encoding="utf-8")
    except OSError:
        pass
    if error:
        print(f"{tool}: {error}", file=sys.stderr)


def main(arguments: list[str]) -> int:
    caller = " ".join(arguments) or "unknown"
    folder = Path(os.environ.get(work.FOLDER_VARIABLE) or ROOT / ".rmm")
    try:
        process, failure = start_sound(), ""
    except OSError as error:
        process, failure = None, str(error)
    # 途中で打ち切られても分かるよう、終わったものから記録する
    errors = [end_music()]
    record(folder, caller, "RetroMusicMaster", errors[0])
    if process or failure:
        errors.append(failure or end_sound(process))
        record(folder, caller, "RetroSoundMaster", errors[1])
    return 1 if any(errors) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
