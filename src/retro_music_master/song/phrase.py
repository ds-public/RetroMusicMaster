"""音符の滑りとレガート。規則は documents/02-Specification.md に示す。

音符は開始順に並んでいるものとする。loop_tick はループ開始点で、ループのない曲では None とする。
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

type Note = Mapping[str, Any]


@dataclass(frozen=True)
class Glide:
    """滑り始めるノート番号。滑らない場合は None とする。

    ループ開始点の後の最初の音符だけは、2周目以降の直前の音が、1周目と違うことがある。
    """

    first: int | None
    later: int | None


def loop_head(notes: Sequence[Note], loop_tick: int | None) -> int | None:
    """ループ開始点の後の最初の音符の番号を返す。"""
    if loop_tick is None:
        return None
    return next((i for i, note in enumerate(notes) if note["start"] >= loop_tick), None)


def phrases(track: Mapping[str, Any], loop_tick: int | None) -> list[list[Note]]:
    """レガートでつながる音符を、1つの並びにまとめて返す。"""
    notes = track["notes"]
    if track["mode"] != "mono" or not any(note.get("legato") for note in notes):
        return [[note] for note in notes]
    # 開始点をまたいでつなぐと、周によって音が変わるため、必ず切る
    head = loop_head(notes, loop_tick)
    result: list[list[Note]] = []
    for index, note in enumerate(notes):
        if index != head and _follows(notes, index) and note.get("legato"):
            result[-1].append(note)
        else:
            result.append([note])
    return result


def glides(track: Mapping[str, Any], loop_tick: int | None) -> dict[str, Glide]:
    """滑りを指定した音符の ID から、滑り始める高さを引けるようにする。"""
    notes = track["notes"]
    result = {}
    head = None
    for index, note in enumerate(notes):
        if not note.get("glide"):
            continue
        source = note.get("glide_from")
        if source is not None or track["mode"] != "mono":
            result[note["id"]] = Glide(source, source)
            continue
        first = later = notes[index - 1]["pitch"] if index else None
        if loop_tick is not None:
            head = loop_head(notes, loop_tick) if head is None else head
            if index == head:
                later = notes[-1]["pitch"]
        result[note["id"]] = Glide(first, later)
    return result


def glide_length(note: Note) -> int:
    """滑る時間を tick で返す。音符より長い場合は、音符の終わりまでとする。"""
    return min(note.get("glide", 0), note["length"])


def ignored_notes(track: Mapping[str, Any], loop_tick: int | None) -> dict[str, list[str]]:
    """条件に合わず無視する指定を、項目ごとの音符の ID で返す。

    legato は、単音のトラックなら、前の音符の終わりから始まっていないことを示す。
    前の音符がない場合と、ループ開始点で自動で切る場合は含めない。
    """
    notes, mono = track["notes"], track["mode"] == "mono"
    head = loop_head(notes, loop_tick)
    result: dict[str, list[str]] = {"glide": [], "legato": []}
    for index, note in enumerate(notes):
        if note.get("glide") and note.get("glide_from") is None and not mono:
            result["glide"].append(note["id"])
        if note.get("legato") and not (mono and (index == head or _follows(notes, index))):
            result["legato"].append(note["id"])
    return result


def _follows(notes: Sequence[Note], index: int) -> bool:
    previous = notes[index - 1] if index else None
    return previous is not None and (
        previous["start"] + previous["length"] == notes[index]["start"]
    )
