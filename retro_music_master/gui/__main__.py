"""rmm gui と rmm-gui.bat から、別のプロセスとして起動される入口。

起動の成否を、標準出力の1行の JSON で伝える。標準出力がない場合は画面で伝える。
"""

import json
import os
import sys
import traceback
from pathlib import Path


def _report(**document: object) -> bool:
    """呼び出し元に伝え、以後は標準出力を使わない。"""
    if sys.stdout is None:
        return False
    try:
        print(json.dumps(document), flush=True)
        # 呼び出し元が、この画面の終了まで待つことを防ぐ
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, 1)
        os.close(null)
    except OSError:
        return False
    return True


def _fail(code: str, message: str) -> None:
    if not _report(code=code, message=message) and sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "RetroMusicMaster", 0x10)


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    try:
        from retro_music_master.gui.app import run
    except ImportError as error:
        message = f"画面の表示に必要なライブラリがありません。setup.bat を実行してください: {error}"
        _fail("library_missing", message)
        return 4
    try:
        return run(path, lambda: _report(code="ready", message=""))
    except Exception as error:
        traceback.print_exc()
        _fail("internal_error", f"画面を起動できませんでした: {error}")
        return 5


if __name__ == "__main__":
    sys.exit(main())
