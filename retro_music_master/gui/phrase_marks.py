"""滑りとレガートの、ピアノロールに示す印と、反映されない理由。"""

from dataclasses import dataclass

from retro_music_master.song.document import Note, Track
from retro_music_master.song.phrase import glides, ignored_notes, loop_head


@dataclass(frozen=True)
class Mark:
    """1つの音符の印。source は滑り始める高さ、previous は前の音符とする。"""

    note: Note
    source: int | None = None
    previous: Note | None = None
    # 反映されない理由。空なら反映される
    glide_problem: str = ""
    legato_problem: str = ""


def phrase_marks(track: Track, loop_start: int | None, unpitched: bool) -> dict[str, Mark]:
    """滑りかレガートを指定した音符だけの印を、ID から引けるようにして返す。"""
    notes = track["notes"]
    if not any(note.get("glide") or note.get("legato") for note in notes):
        return {}
    sources = glides(track, loop_start)
    ignored = {name: set(values) for name, values in ignored_notes(track, loop_start).items()}
    head = loop_head(notes, loop_start)
    mono = track["mode"] == "mono"
    marks = {}
    for index, note in enumerate(notes):
        source, glide_problem, legato_problem = None, "", ""
        if note.get("glide"):
            if note["id"] in sources:
                found = sources[note["id"]]
                source = found.later if found.first is None else found.first
            if unpitched:
                glide_problem = "音色に音高がないため、滑りません"
            elif note["id"] in ignored["glide"]:
                glide_problem = "和音のトラックでは、滑り始める高さが必要です"
            elif source is None:
                glide_problem = "前の音符がないため、滑りません"
        if note.get("legato"):
            if note["id"] in ignored["legato"]:
                legato_problem = (
                    "前の音符の終わりから始まっていないため、つながりません"
                    if mono
                    else "和音のトラックでは、つながりません"
                )
            elif index == head:
                legato_problem = "ループ開始点の音は、鳴らし直します"
        if note.get("glide") or note.get("legato"):
            previous = notes[index - 1] if index else None
            marks[note["id"]] = Mark(note, source, previous, glide_problem, legato_problem)
    return marks
