"""異常終了に備えた、未保存の内容の控え。動作は documents/10-Quality.md に示す。"""

import contextlib
import hashlib
import itertools
import json
import os
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from retro_music_master.gui.editor import Draft
from retro_music_master.gui.settings import settings_folder
from retro_music_master.issues import ContentError, FileError, Issue, IssueError
from retro_music_master.json_text import parse
from retro_music_master.song.document import validate
from retro_music_master.song.folder import Tone
from retro_music_master.song.tone import digest, parse_tone
from retro_music_master.storage import read_bytes, save, try_lock, unlock

_FORMAT = "retro_music_master_recovery"
_EXTENSION = ".recovery.json"
# 一度に変換する音符の数
_CHUNK = 1000


@dataclass(frozen=True)
class Backup:
    """残っていた控え。読めない場合は、draft の代わりに error を持つ。"""

    file: Path
    saved_at: datetime
    draft: Draft | None
    error: str | None = None


class Recovery:
    """編集中の曲の控えを書く。別の画面が使っている控えには触れない。"""

    def __init__(self) -> None:
        self._folder = settings_folder() / "recovery"
        self._path: Path | None = None
        self._lock: IO[bytes] | None = None
        self._writer: threading.Thread | None = None
        self._writing = threading.Lock()
        # 古い控えが、後から書き終わって残ることを防ぐための番号
        self._number = 0
        # 最後に失敗した理由。画面が読み取って知らせる
        self.failure: str | None = None

    def backups(self, song: Path | None = None) -> list[Backup]:
        """使われていない控えを新しい順に返す。song を渡すと、その曲の控えだけを返す。"""
        if not self._folder.is_dir():
            return []
        pattern = _file_name(song) if song else _EXTENSION
        files = list(self._folder.glob(f"*{pattern}"))
        found = [_read(file) for file in files if not _in_use(file)]
        return sorted(found, key=lambda backup: backup.saved_at, reverse=True)

    def start(self, song: Path | None) -> None:
        """この曲の控えを使い始める。まだ保存していない曲では None を渡す。"""
        self.finish()
        if song is None:
            self._start_unsaved()
            return
        self._path = self._folder / _file_name(song)
        with contextlib.suppress(OSError):
            self._folder.mkdir(parents=True, exist_ok=True)
            file = open(_lock_path(self._path), "a+b")
            if try_lock(file):
                self._lock = file
            else:
                # 同じ曲を別の画面でも開いている場合は、別の名前で残す
                file.close()
                self._path = self._path.with_name(f"{os.getpid()}-{self._path.name}")
                self._lock = open(_lock_path(self._path), "a+b")
                try_lock(self._lock)

    def _start_unsaved(self) -> None:
        """空いている番号の控えを使う。別の画面が使うものと、復旧していないものは避ける。"""
        self._path = self._folder / f"new-{os.getpid()}{_EXTENSION}"
        with contextlib.suppress(OSError):
            self._folder.mkdir(parents=True, exist_ok=True)
            for number in itertools.count(1):
                path = self._folder / f"new-{number}{_EXTENSION}"
                file = open(_lock_path(path), "a+b")
                # 控えの有無は、ほかの画面に使われないようにしてから調べる
                if try_lock(file):
                    if not path.exists():
                        self._path, self._lock = path, file
                        return
                    unlock(file)
                    file.close()
                    remove(_lock_path(path))
                else:
                    file.close()

    def adopt(self, file: Path) -> None:
        """復旧した控えを、この画面の控えとして引き継ぐ。"""
        if self._path and file != self._path:
            with contextlib.suppress(OSError):
                file.replace(self._path)

    def write(self, draft: Draft) -> bool:
        """画面を止めないよう、別のスレッドで書く。前の控えを書いている間は、何もせず False を返す。"""
        if self._path is None or (self._writer and self._writer.is_alive()):
            return False
        arguments = (self._path, self._number, draft)
        self._writer = threading.Thread(target=self._save, args=arguments)
        self._writer.start()
        return True

    def clear(self) -> None:
        """保存や破棄によって要らなくなった控えを消す。"""
        with self._writing:
            self._number += 1
            if self._path:
                remove(self._path)

    def finish(self) -> None:
        """控えの使用を終える。残した控えは、次に開いたときに復旧できる。"""
        if self._writer:
            self._writer.join()
        if self._lock and self._path:
            with contextlib.suppress(OSError):
                unlock(self._lock)
            self._lock.close()
            with contextlib.suppress(OSError):
                _lock_path(self._path).unlink()
        self._path = self._lock = None

    def _save(self, path: Path, number: int, draft: Draft) -> None:
        document = {
            "format": _FORMAT,
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "path": str(draft.path) if draft.path else None,
            "revision": draft.revision,
            "song": draft.song,
            "tones": [
                {"entry": tone.entry, "content": tone.content.decode("utf-8")}
                for tone in draft.tones
            ],
        }
        content = "".join(_encode(document)).encode("utf-8")
        with self._writing:
            if number != self._number:
                return
            try:
                self._folder.mkdir(parents=True, exist_ok=True)
                save(path, content, overwrite=True)
                self.failure = None
            except (OSError, FileError) as error:
                self.failure = str(error)


def remove(file: Path) -> None:
    with contextlib.suppress(OSError):
        file.unlink(missing_ok=True)


def set_aside(file: Path) -> None:
    """壊れた控えを、次の起動で調べない名前に変える。"""
    with contextlib.suppress(OSError):
        file.replace(file.with_name(f"{file.name}.broken"))


def _encode(document: dict[str, Any]) -> Iterator[str]:
    """JSON を少しずつ作る。一度に作ると、その間は再生が途切れる場合がある。"""
    song = document["song"]
    tracks = [{**track, "notes": []} for track in song["tracks"]]
    frame = {**document, "song": {**song, "tracks": tracks}, "notes": None}
    yield json.dumps(frame, ensure_ascii=False)[: -len("null}")]
    yield "["
    for index, track in enumerate(song["tracks"]):
        yield ", [" if index else "["
        notes = track["notes"]
        for start in range(0, len(notes), _CHUNK):
            yield ", " if start else ""
            yield json.dumps(notes[start : start + _CHUNK])[1:-1]
        yield "]"
    yield "]}"


def _file_name(song: Path) -> str:
    key = os.path.normcase(os.path.realpath(song)).encode("utf-8", "surrogatepass")
    return hashlib.sha256(key).hexdigest()[:32] + _EXTENSION


def _lock_path(file: Path) -> Path:
    return file.with_name(file.name + ".lock")


@contextlib.contextmanager
def _opened(path: Path) -> Iterator[IO[bytes]]:
    file = open(path, "r+b")
    try:
        yield file
    finally:
        file.close()


def _in_use(file: Path) -> bool:
    """別の画面が使っているかを返す。異常終了した画面のロックは、OS が解除している。"""
    try:
        with _opened(_lock_path(file)) as lock:
            if not try_lock(lock):
                return True
            unlock(lock)
    except OSError:
        pass
    return False


def _read(file: Path) -> Backup:
    try:
        saved_at = datetime.fromtimestamp(file.stat().st_mtime)
    except OSError:
        saved_at = datetime.now()
    try:
        document = parse(read_bytes(file))
        if not isinstance(document, dict) or document.get("format") != _FORMAT:
            raise ValueError("控えの形式が正しくありません。")
        # 音符は、トラックの順に分けて保存している
        for track, notes in zip(document["song"]["tracks"], document["notes"], strict=True):
            track["notes"] = notes
        song = validate(document["song"])
        tones = tuple(_tone(item) for item in document["tones"])
        path = None if document["path"] is None else Path(document["path"])
        draft = Draft(path, int(document["revision"]), song, tones)
        return Backup(file, datetime.fromisoformat(document["saved_at"]), draft)
    except (IssueError, ValueError, TypeError, KeyError, AttributeError) as error:
        return Backup(file, saved_at, None, str(error))


def _tone(item: dict[str, Any]) -> Tone:
    content = item["content"].encode("utf-8")
    entry = item["entry"]
    if digest(content) != entry["sha256"]:
        raise ContentError([Issue("invalid_tone", "控えの音色が壊れています。")])
    return Tone(entry, content, parse_tone(content))
