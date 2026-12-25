"""曲の間で使う、トラックと音色のコピー。画面のライブラリには依存しない。

コピーした内容はメモリーだけに置く。貼り付けた音色も、曲を保存するまでファイルに書かない。
"""

import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from retro_music_master.gui.disk import Content
from retro_music_master.issues import ContentError, Issue
from retro_music_master.song.document import Track, find, tone_file_name
from retro_music_master.song.folder import Tone, same_sound


@dataclass(frozen=True)
class ToneClip:
    """コピーした音色。ファイルを読めない音色では、tone を None とする。"""

    entry: dict[str, str]
    tone: Tone | None


@dataclass(frozen=True)
class TrackClip:
    """コピーしたトラックと、それが使う音色。"""

    track: Track
    tones: tuple[ToneClip, ...]


class Clipboard:
    def __init__(self) -> None:
        self.track: TrackClip | None = None
        self.tone: ToneClip | None = None

    def copy_track(self, content: Content, track: Track) -> None:
        names = [track["tone"]] if "tone" in track else [key["tone"] for key in track["keys"]]
        # 同じ音色を複数の鍵で使っていても、1 つにまとめる
        tones = tuple(_clip(content, name) for name in dict.fromkeys(names))
        self.track = TrackClip(track, tones)

    def copy_tone(self, content: Content, name: str) -> None:
        self.tone = _clip(content, name)


def registered(content: Content, clip: ToneClip) -> str | None:
    """同じ音の音色が登録されていれば、その ID を返す。同じ ID のものを優先する。"""
    names = []
    for entry in content.song["tones"]:
        tone = content.tones.get(entry["id"])
        if clip.tone is None:
            same = entry["sha256"] == clip.entry["sha256"]
        else:
            # ファイルを読めない音色は、内容が同じはずでも使わない
            same = tone is not None and same_sound(entry, tone, clip.tone)
        if same:
            names.append(entry["id"])
    return clip.entry["id"] if clip.entry["id"] in names else next(iter(names), None)


def new_tone(clip: ToneClip, used: Collection[str]) -> Tone:
    """登録する音色を返す。ID が使われていれば番号を付ける。表示名は引き継ぐ。"""
    if clip.tone is None:
        message = f"音色「{clip.entry['id']}」のファイルを読めないため、貼り付けられません。"
        raise ContentError([Issue("tone_unavailable", message)])
    name = clip.entry["id"]
    if name in used:
        base = re.sub(r"_[0-9]+$", "", name)[:28]
        name = next(f"{base}_{n}" for n in range(2, 1000) if f"{base}_{n}" not in used)
    value = clip.entry["sha256"]
    label = {"name": clip.entry["name"]} if "name" in clip.entry else {}
    entry = {"id": name, **label, "file": tone_file_name(name, value), "sha256": value}
    return Tone(entry, clip.tone.content, clip.tone.document)


def place_track(content: Content, clip: TrackClip) -> tuple[dict[str, Any], list[Tone]]:
    """貼り付けるトラックと、貼り付け先に足りない音色を返す。"""
    song = content.song
    used = {entry["id"] for entry in song["tones"]}
    names: dict[str, str] = {}
    added: list[Tone] = []
    for item in clip.tones:
        name = registered(content, item)
        if name is None:
            tone = new_tone(item, used)
            name = tone.entry["id"]
            used.add(name)
            added.append(tone)
        names[item.entry["id"]] = name

    track: dict[str, Any] = dict(clip.track)
    if "tone" in track:
        track["tone"] = names[track["tone"]]
    if "keys" in track:
        track["keys"] = [{**key, "tone": names[key["tone"]]} for key in track["keys"]]
    # 音符の ID は、貼り付け先の曲で付け直す
    track["notes"] = [
        {key: value for key, value in note.items() if key != "id"} for note in track["notes"]
    ]
    if find(song["tracks"], track["id"]):
        track["id"] = free_track_id(song["tracks"], track["id"])
    if any(other["name"] == track["name"] for other in song["tracks"]):
        track["name"] = f"{track['name'][:190]} のコピー"
    return track, added


def free_track_id(tracks: list[Track], text: str) -> str:
    """text の末尾の番号を変え、使われていないトラックの ID にする。"""
    base = re.sub(r"_?[0-9]+$", "", text)[:28] or "track"
    names = {track["id"] for track in tracks}
    return next(f"{base}{n}" for n in range(1, 1000) if f"{base}{n}" not in names)


def _clip(content: Content, name: str) -> ToneClip:
    return ToneClip(find(content.song["tones"], name), content.tones.get(name))
