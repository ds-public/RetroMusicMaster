"""曲フォルダの読み書き。規則は documents/02-Specification.md に示す。"""

import contextlib
import hashlib
import os
import re
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

import retro_synth

from retro_music_master.issues import ContentError, FileError, Issue, IssueError, RevisionError
from retro_music_master.json_text import format_json, parse
from retro_music_master.song.document import Song, find, tone_file_name, validate
from retro_music_master.song.presets import display_name
from retro_music_master.song.tone import digest, normalize, parse_tone
from retro_music_master.storage import file_error, read_bytes, save, try_lock, unlock
from retro_music_master.system_folder import system_folder

SONG_EXTENSION = ".rmm.json"
TONE_FOLDER = "tones"

_TONE_FILE = re.compile(r"[a-z][a-z0-9_]{0,31}-[0-9a-f]{8}\.rtone\.json")
# 他の保存を待つ時間の上限と、確かめる間隔（秒）
_LOCK_TIMEOUT = 30
_LOCK_INTERVAL = 0.05
_DELETE_TIMEOUT = 1


@dataclass(frozen=True)
class Tone:
    """登録する音色。content は改行を揃えた音色 JSON とする。"""

    entry: dict[str, str]
    content: bytes
    document: dict[str, Any]


@dataclass(frozen=True)
class Change:
    """曲の更新内容。song は検証済みの曲、new_tones は新しく保存する音色とする。"""

    song: Song
    new_tones: tuple[Tone, ...] = ()


def load_song(path: Path) -> Song:
    try:
        return validate(parse(read_bytes(path)))
    except ContentError as error:
        for issue in error.issues:
            issue.details.setdefault("file", str(path))
        raise


def load_tones(path: Path, song: Song) -> tuple[dict[str, Tone], list[Issue]]:
    """使える音色と、使えない音色の警告を返す。"""
    tones, warnings = {}, []
    for entry in song["tones"]:
        try:
            tones[entry["id"]] = read_tone(path, entry)
        except IssueError as error:
            message = f"音色「{entry['id']}」を使えません。{error}"
            details = {"path": f"tones.{entry['id']}", "file": entry["file"]}
            warnings.append(Issue("tone_unavailable", message, details))
    return tones, warnings


def read_tone(path: Path, entry: dict[str, str]) -> Tone:
    """曲フォルダの音色を、ハッシュを照合して読む。"""
    content = read_bytes(_tone_path(path, entry))
    if digest(content) != entry["sha256"]:
        message = "音色ファイルの内容が、登録したときから変わっています。"
        raise ContentError([Issue("invalid_tone", message)])
    return Tone(entry, normalize(content), parse_tone(content))


def import_tone(identifier: str, source: Path) -> Tone:
    """登録する音色 JSON を読む。"""
    content = normalize(read_bytes(source))
    try:
        document = parse_tone(content)
    except ContentError as error:
        for issue in error.issues:
            issue.details.setdefault("file", str(source))
        raise
    value = digest(content)
    entry = {"id": identifier, "file": tone_file_name(identifier, value), "sha256": value}
    return Tone(entry, content, document)


def create_song(path: Path, song: Song, tones: tuple[Tone, ...], dry_run: bool) -> Song:
    """新しい曲を保存する。既存の曲は上書きしない。"""
    path = path.absolute()
    with _locked(path):
        _check_new_song(path)
        song = validate({**song, "revision": 1, "engine_version": retro_synth.__version__})
        if dry_run:
            return song
        created = not path.parent.exists()
        try:
            if created:
                path.parent.mkdir()
            _save_tones(path, tones)
            save(path, format_json(song).encode("utf-8"), overwrite=False)
        except OSError as error:
            raise file_error("write_failed", path, "曲を保存できません", error) from error
        finally:
            if created and not path.exists():
                _remove_unfinished(path, tones)
    return song


def update_song(
    path: Path, revision: int, change: Callable[[Song], Change], dry_run: bool = False
) -> Song:
    """更新番号を確かめ、曲を変えて保存する。dry_run では保存せず、番号も変えない。"""
    with _locked(path):
        song = load_song(path)
        check_revision(song, revision)
        result = change(song)
        updated = {**result.song, "engine_version": retro_synth.__version__}
        if dry_run:
            return updated
        updated["revision"] = revision + 1
        _save_tones(path, result.new_tones)
        save(path, format_json(updated).encode("utf-8"), overwrite=True)
    return updated


def clean_song(path: Path, revision: int, dry_run: bool) -> list[str]:
    """参照されていない音色ファイルを削除し、その名前を返す。"""
    with _locked(path):
        song = load_song(path)
        check_revision(song, revision)
        folder = path.parent / TONE_FOLDER
        used = {tone["file"] for tone in song["tones"]}
        try:
            names = sorted(item.name for item in folder.iterdir()) if folder.is_dir() else []
            # 利用者が置いた別のファイルは消さない
            unused = [name for name in names if _TONE_FILE.fullmatch(name) and name not in used]
            for name in unused:
                if not dry_run:
                    (folder / name).unlink()
        except OSError as error:
            raise file_error("write_failed", folder, "音色を削除できません", error) from error
    return unused


def check_revision(song: Song, revision: int) -> None:
    if song["revision"] != revision:
        message = (
            f"曲が更新されています（指定は {revision}、現在は {song['revision']}）。"
            "曲を読み直してから編集し直してください。"
        )
        details = {"value": revision, "allowed": song["revision"]}
        raise RevisionError([Issue("revision_conflict", message, details)])


def engine_warnings(song: Song) -> list[Issue]:
    saved = song["engine_version"]
    if saved in (None, retro_synth.__version__):
        return []
    message = (
        f"合成エンジンの版が、保存したときの {saved} から {retro_synth.__version__} に"
        "変わっています。音が変わる可能性があります。"
    )
    details = {"value": saved, "allowed": retro_synth.__version__}
    return [Issue("engine_version_changed", message, details)]


def with_tone(song: Song, tone: Tone) -> Song:
    """音色を登録した曲を返す。登録済みの ID なら、割り当てを保って差し替える。"""
    entries = [
        _replaced(item, tone.entry) if item["id"] == tone.entry["id"] else item
        for item in song["tones"]
    ]
    if find(song["tones"], tone.entry["id"]) is None:
        entries.append(tone.entry)
    return validate({**song, "tones": entries})


def _replaced(before: dict[str, str], after: dict[str, str]) -> dict[str, str]:
    """差し替えた音色の登録内容を返す。利用者が付けた表示名は残す。"""
    named = {"name": before["name"]} if "name" in before else {}
    return {"id": after["id"], **named, **after}


def same_sound(entry: dict[str, str], registered: Tone | None, tone: Tone) -> bool:
    """登録した音色が、同じ音かを返す。名前と説明だけの違いは区別しない。"""
    if entry["sha256"] == tone.entry["sha256"]:
        return True
    return registered is not None and registered.document["tone"] == tone.document["tone"]


def tone_names(song: Song, tones: Mapping[str, Tone]) -> dict[str, str]:
    """音色 ID ごとの表示名を返す。同じ名前には番号を付けて、見分けられるようにする。"""
    result: dict[str, str] = {}
    used: set[str] = set()
    for entry in song["tones"]:
        tone = tones.get(entry["id"])
        base = entry.get("name") or (display_name(tone.document) if tone else entry["id"])
        name, number = base, 2
        while name in used:
            name, number = f"{base} {number}", number + 1
        used.add(name)
        result[entry["id"]] = name
    return result


def _tone_path(path: Path, entry: dict[str, str]) -> Path:
    return path.parent / TONE_FOLDER / entry["file"]


def _save_tones(path: Path, tones: tuple[Tone, ...]) -> None:
    for tone in tones:
        destination = _tone_path(path, tone.entry)
        try:
            destination.parent.mkdir(exist_ok=True)
        except OSError as error:
            raise file_error("write_failed", destination, "保存できません", error) from error
        # 同じ内容なら書かない。壊れているファイルだけは、正しい内容に直す
        if not destination.exists() or digest(read_bytes(destination)) != tone.entry["sha256"]:
            save(destination, tone.content, overwrite=True)


def _check_new_song(path: Path) -> None:
    folder = path.parent
    if path.exists():
        raise file_error("file_exists", path, "曲がすでにあります。別の場所を指定してください")
    if not folder.exists():
        if not folder.parent.is_dir():
            raise file_error("write_failed", folder, "保存先のフォルダの上の階層がありません")
        return
    if not folder.is_dir():
        raise file_error("write_failed", folder, "保存先のフォルダと同じ名前のファイルがあります")
    other = next(iter(sorted(folder.glob(f"*{SONG_EXTENSION}"))), None)
    if other:
        raise file_error("file_exists", other, "フォルダに別の曲があります。1曲ごとに分けてください")


def _remove_unfinished(path: Path, tones: tuple[Tone, ...]) -> None:
    """途中で失敗した新しいフォルダを片付ける。自分で作ったものだけを消す。"""
    with contextlib.suppress(OSError):
        for tone in tones:
            _tone_path(path, tone.entry).unlink(missing_ok=True)
        if (path.parent / TONE_FOLDER).exists():
            (path.parent / TONE_FOLDER).rmdir()
        path.parent.rmdir()


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    """同じ曲フォルダへの保存を1つずつにする。異常終了した場合は OS が解除する。"""
    # 曲フォルダに余分なファイルを残さないよう、ツールのフォルダに置き、使い終えたら消す
    folder = system_folder() / "locks"
    key = os.path.normcase(os.path.realpath(path.parent))
    name = hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()[:32]
    lock = folder / f"{name}.lock"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        file = _acquire(lock, path)
    except OSError as error:
        raise file_error("write_failed", folder, "保存の準備ができません", error) from error
    try:
        yield
    finally:
        if os.name != "nt":
            lock.unlink(missing_ok=True)
        unlock(file)
        file.close()
        if os.name == "nt":
            # 次の保存が開いていれば消せない。その保存が消す
            with contextlib.suppress(OSError):
                lock.unlink()


def _acquire(lock: Path, path: Path) -> IO[bytes]:
    start = time.monotonic()
    while True:
        waited = time.monotonic() - start
        try:
            file = open(lock, "a+b")
        except PermissionError:
            # Windows では、前の保存がロックのファイルを消している途中だと開けない
            if os.name != "nt" or waited > _DELETE_TIMEOUT:
                raise
        else:
            # 開いてからロックするまでに消されていれば、作り直す（Windows では、開いている間は消せない）
            if try_lock(file):
                if os.name == "nt" or _same_file(file, lock):
                    return file
            file.close()
            if waited > _LOCK_TIMEOUT:
                raise _busy(path)
        time.sleep(_LOCK_INTERVAL)


def _same_file(file: IO[bytes], path: Path) -> bool:
    return path.exists() and os.path.samestat(os.fstat(file.fileno()), path.stat())


def _busy(path: Path) -> FileError:
    message = "他の保存が終わらないため、中止しました。時間をおいて再実行してください"
    return file_error("write_failed", path, message)
