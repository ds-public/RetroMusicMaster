"""既存のファイルを守りながら読み書きする共通の処理。"""

import contextlib
import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO, BinaryIO

from retro_music_master.issues import FileError, Issue

# 他のプログラムが一瞬だけ開いている場合に、読み込みと置き換えをやり直す回数と間隔（秒）
_RETRIES = 20
_RETRY_INTERVAL = 0.05


def read_bytes(path: Path) -> bytes:
    if path.is_dir():
        raise file_error("read_failed", path, "フォルダではなくファイルを指定してください")
    try:
        return _retry(path.read_bytes)
    except FileNotFoundError:
        raise file_error("file_not_found", path, "ファイルがありません") from None
    except OSError as error:
        raise file_error("read_failed", path, "ファイルを読み込めません", error) from error


def check_destination(path: Path, overwrite: bool) -> None:
    """保存できない場所を、時間のかかる処理の前に見つける。"""
    if path.is_dir():
        raise file_error("write_failed", path, "保存先がフォルダです")
    if not path.parent.is_dir():
        raise file_error("write_failed", path, "保存先のフォルダがありません")
    if path.exists() and not overwrite:
        raise _exists(path)


def save(path: Path, content: bytes, overwrite: bool) -> None:
    """一時ファイルに書き、読み戻して確かめてから置き換える。"""

    def verify(temporary: Path) -> None:
        if temporary.read_bytes() != content:
            raise ValueError("保存した内容が元のデータと一致しません")

    save_stream(path, overwrite, lambda file: file.write(content), verify)


def save_stream(
    path: Path,
    overwrite: bool,
    write: Callable[[BinaryIO], object],
    verify: Callable[[Path], None],
) -> None:
    """save と同じ手順で、少しずつ書く。verify は、誤りがあれば ValueError を送出する。"""
    check_destination(path, overwrite)
    temporary = None
    try:
        handle, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        temporary = Path(name)
        with os.fdopen(handle, "wb") as file:
            write(file)
            file.flush()
            os.fsync(file.fileno())
        verify(temporary)
        if overwrite:
            _retry(lambda: os.replace(temporary, path))
        else:
            # 確認した後に作られたファイルも上書きしない（Windows の rename の性質）
            os.rename(temporary, path)
    except FileExistsError:
        raise _exists(path) from None
    except OSError as error:
        raise file_error("write_failed", path, "ファイルを保存できません", error) from error
    except ValueError as error:
        raise file_error("write_failed", path, str(error)) from error
    finally:
        if temporary is not None:
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)


def file_error(
    code: str, path: Path, message: str, cause: OSError | None = None
) -> FileError:
    reason = f"（{cause.strerror or cause}）" if cause else ""
    return FileError([Issue(code, f"{message}{reason}: {path}", {"file": str(path)})])


def _retry[Result](action: Callable[[], Result]) -> Result:
    """他のプログラムが開いている間の失敗を、短い時間だけやり直す。"""
    for _ in range(_RETRIES):
        try:
            return action()
        except PermissionError:
            time.sleep(_RETRY_INTERVAL)
    return action()


def _exists(path: Path) -> FileError:
    return file_error("file_exists", path, "ファイルがすでにあります。上書きする場合は --force を指定してください")


if os.name == "nt":
    import msvcrt

    def try_lock(file: IO[bytes]) -> bool:
        """他のプログラムが使っていなければ、ファイルを占有する。"""
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def unlock(file: IO[bytes]) -> None:
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def try_lock(file: IO[bytes]) -> bool:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def unlock(file: IO[bytes]) -> None:
        fcntl.flock(file, fcntl.LOCK_UN)
