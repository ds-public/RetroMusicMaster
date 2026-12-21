"""「melody.volume」のような、曲の中の場所の書き方。"""

from dataclasses import dataclass
from typing import Any

from retro_music_master.issues import ContentError, Issue
from retro_music_master.song.document import Note, Song, Track, find, suggestion, unknown_field
from retro_music_master.song.fields import (
    MANAGED_FIELDS,
    PHRASE_FIELDS,
    SONG_FIELDS,
    SONG_NAMES,
    TRACK_FIELDS,
    Field,
    Group,
    note_fields,
)


@dataclass(frozen=True)
class Place:
    """場所の解決結果。owner は値を持つ辞書、name は項目名とする。name が空なら全体を指す。"""

    owner: dict[str, Any]
    name: str
    # 編集できない項目では None
    field: Field | None
    track: Track | None = None

    @property
    def value(self) -> Any:
        if not self.name:
            return self.owner
        # 初期値のままの滑りとレガートは、音符に書かれていない
        if self.name in PHRASE_FIELDS and self.name not in self.owner:
            return PHRASE_FIELDS[self.name].default
        return self.owner[self.name]


def locate(song: Song, path: Any) -> Place:
    """場所を探す。見つからない場合は ContentError にする。"""
    if not isinstance(path, str):
        raise _error("invalid_type", "", "場所は「melody.volume」のような文字列で指定してください。")
    head, _, name = path.partition(".")
    if not name and head in SONG_NAMES:
        return Place(song, head, SONG_FIELDS.get(head))
    group = SONG_FIELDS.get(head)
    if isinstance(group, Group):
        if name not in group.fields:
            message = unknown_field(path, name)
            raise _error("unknown_field", path, message, suggestion(name, group.fields))
        return Place(song[head], name, group.fields[name])
    owner, track = find_owner(song, head)
    if owner is None:
        identifiers = [item["id"] for item in song["tracks"]]
        message = f"「{head[:100]}」という項目、トラック、音符はありません。"
        details = suggestion(head, [*SONG_FIELDS, *MANAGED_FIELDS, *identifiers])
        raise _error("unknown_reference", path, message, details)
    if not name:
        return Place(owner, "", None, track)
    names = owner if owner is track or track is None else ("id", *note_fields(track["type"]))
    if name not in names:
        message = unknown_field(path, name)
        raise _error("unknown_field", path, message, suggestion(name, names))
    if owner is track:
        fixed = ("id", "type")
        field = None if name in fixed else TRACK_FIELDS[track["type"]].get(name)
    else:
        field = None if track is None else note_fields(track["type"]).get(name)
    return Place(owner, name, field, track)


def find_owner(song: Song, identifier: str) -> tuple[Track | Note | None, Track | None]:
    """ID の示すトラックか音符と、それを含むトラックを返す。"""
    track = find(song["tracks"], identifier)
    if track:
        return track, track
    for track in song["tracks"]:
        note = find(track["notes"], identifier)
        if note:
            return note, track
    return None, None


def _error(
    code: str, path: str, message: str, details: dict[str, Any] | None = None
) -> ContentError:
    return ContentError([Issue(code, message, {"path": path[:100], **(details or {})})])
