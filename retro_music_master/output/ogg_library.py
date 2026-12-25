"""Ogg Vorbis の変換に使う、任意のライブラリ soundfile の確認。

Ogg を扱うときだけ読み込む。自動では導入せず、導入のコマンドを示す。
"""

import importlib
import re
import sys
from pathlib import Path
from types import ModuleType

from retro_music_master.issues import Issue, LibraryError

_NAME = "soundfile"


def load_library() -> ModuleType:
    """soundfile を読み込む。Vorbis を扱えない場合は、導入方法を示す LibraryError とする。"""
    try:
        library = importlib.import_module(_NAME)
        supported = "VORBIS" in library.available_subtypes("OGG")
    except ModuleNotFoundError as error:
        if error.name == _NAME:
            raise _missing() from None
        raise _broken(f"必要な部品がありません: {error.name}") from error
    except Exception as error:
        # 壊れ方によって例外の種類が変わるため、理由として伝える
        raise _broken(f"読み込めません: {error}") from error
    if not supported:
        raise _broken("Ogg Vorbis に対応していません")
    return library


def find_problem() -> LibraryError | None:
    """Ogg を書き出せない場合に、その理由を返す。"""
    try:
        load_library()
    except LibraryError as error:
        return error
    return None


def install_command(*options: str) -> str:
    """今動いている Python に導入する、PowerShell のコマンドを返す。"""
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        # 画面用の Python では、導入の経過が表示されない
        python = python.with_name("python.exe")
    # PowerShell の引用符の中で、特別な意味を持つ文字を打ち消す
    quoted = re.sub("([`$\"“”„])", r"`\1", str(python))
    return " ".join([f'& "{quoted}"', "-m pip install --no-cache-dir", *options])


def _missing() -> LibraryError:
    command = install_command(_NAME)
    message = (
        f"Ogg の書き出しには追加ライブラリ {_NAME} が必要です。"
        "次のコマンドを PowerShell で実行してください。WAV と MIDI は、このまま書き出せます。"
    )
    return _error("library_missing", message, command)


def _broken(reason: str) -> LibraryError:
    # 使用中の NumPy まで入れ直さないよう、依存するライブラリは対象を絞る
    command = install_command("--force-reinstall", "--no-deps", _NAME, "typing-extensions")
    message = (
        f"追加ライブラリ {_NAME} を利用できません（{reason}）。"
        "次のコマンドを PowerShell で実行して入れ直してください。"
        "直らない場合は setup.bat を実行してください。"
    )
    return _error("library_broken", message, command)


def _error(code: str, message: str, command: str) -> LibraryError:
    return LibraryError([Issue(code, message, {"library": _NAME, "command": command})])
