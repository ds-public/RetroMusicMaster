"""選択中のトラックの音符の編集。マウス、キー、数値欄から共通に使う。"""

from dataclasses import dataclass, replace
from typing import Any

from retro_music_master.gui.state import Placement, State
from retro_music_master.song.document import Note
from retro_music_master.song.fields import PHRASE_FIELDS
from retro_music_master.song.timing import QUARTER

_NUDGE = QUARTER // 16
NO_TRACK = "音符を加えるトラックがありません。先にトラックを追加してください。"


@dataclass(frozen=True)
class _Clip:
    """コピーした音符。開始位置は、最初の音符からの差とする。"""

    notes: tuple[Placement, ...]


class NoteActions:
    def __init__(self, state: State) -> None:
        self._state = state
        self._clip: _Clip | None = None
        # 次に加える音符の長さと強さ。直前に編集した音符に合わせる
        self.length = QUARTER
        self.velocity = 100

    def add(self, notes: list[Placement]) -> bool:
        """音符を加えて選択する。"""
        track = self._state.track
        if track is None or not notes:
            return False
        values = [
            {
                "start": note.start,
                "length": note.length,
                "pitch": note.pitch,
                "velocity": note.velocity,
                # ドラムトラックでは、滑りとレガートを使えない
                **(note.phrase if track["type"] != "drum" else {}),
            }
            for note in notes
        ]
        longer = self._state.lengthen(max(note.start + note.length for note in notes))
        operation = {"op": "add_notes", "track": track["id"], "notes": values}
        edited = self._state.apply([operation, *longer])
        if edited is None:
            return False
        self._state.select(edited.added[0]["notes"])
        self.remember(notes[-1].length, notes[-1].velocity)
        return True

    def move(self, ticks: int, semitones: int) -> bool:
        """選択中の音符を動かす。"""
        identifiers = list(self._state.selected)
        if not identifiers or not (ticks or semitones):
            return False
        operation = {"op": "move_notes", "ids": identifiers, "ticks": ticks, "semitones": semitones}
        notes = self._state.selected_notes()
        longer = self._state.lengthen(max(note["start"] + note["length"] for note in notes) + ticks)
        return self._state.apply([operation, *longer]) is not None

    def nudge(self, steps: int, semitones: int) -> None:
        """キーで、スナップの単位か半音ずつ動かす。"""
        notes = self._state.selected_notes()
        if self.move(steps * (self._state.snap or _NUDGE), semitones) and semitones:
            self._state.sounded.emit(notes[0]["pitch"] + semitones)

    def update(self, values: list[dict[str, Any]]) -> bool:
        """音符ごとに、書いた項目だけを変える。"""
        if not values:
            return False
        operation = {"op": "update_notes", "notes": values}
        longer = self._state.lengthen(self._last_end(values))
        if self._state.apply([operation, *longer]) is None:
            return False
        note = self._state.note
        if note:
            self.remember(note["length"], note["velocity"])
        return True

    def _last_end(self, values: list[dict[str, Any]]) -> int:
        """値を変えた後の、最も後ろの終わりを返す。読めない位置は、操作の検証に任せて含めない。"""
        before = {note["id"]: note for note in self._state.selected_notes()}
        last = 0
        for value in values:
            note = {**before.get(value["id"], {}), **value}
            start, length = note.get("start", 0), note.get("length", 0)
            if isinstance(start, str):
                # 数値欄の開始位置は、「小節:拍」で渡される
                try:
                    start = self._state.meters.parse(start)
                except ValueError:
                    continue
            last = max(last, start + length)
        return last

    def change_velocity(self, identifiers: list[str], change: int) -> bool:
        if not identifiers or not change:
            return False
        operation = {"op": "set_velocity", "ids": identifiers, "add": change}
        return self._state.apply([operation]) is not None

    def delete(self) -> bool:
        if not self._state.selected:
            return False
        operation = {"op": "remove_notes", "ids": list(self._state.selected)}
        return self._state.apply([operation]) is not None

    def quantize(self) -> None:
        """選択中の音符の開始位置を、スナップの単位に揃える。"""
        values = []
        for note in self._state.selected_notes():
            start = self._state.placed(note["start"])
            if start != note["start"]:
                values.append({"id": note["id"], "start": start})
        self.update(values)

    def select_all(self) -> None:
        track = self._state.track
        if track:
            self._state.select(note["id"] for note in track["notes"])

    def copy(self) -> bool:
        notes = self._state.selected_notes()
        if not notes:
            return False
        first = min(note["start"] for note in notes)
        self._clip = _Clip(tuple(placed(note, -first) for note in notes))
        return True

    def cut(self) -> None:
        """コピーしてから消す。消せなければ、前にコピーした内容を残す。"""
        before = self._clip
        if self.copy() and not self.delete():
            self._clip = before

    def paste(self) -> None:
        """再生位置のスナップした位置へ貼り付ける。"""
        if self._clip:
            start = self._state.snapped(self._state.tick)
            self.add([shifted(note, start) for note in self._clip.notes])

    @property
    def can_paste(self) -> bool:
        return self._clip is not None

    def paste_at(self, tick: float, pitch: int | None) -> None:
        """最初の音符が、この場所を含むマスとこの高さから始まるように貼り付ける。

        pitch が None なら、編集中のトラックへ、コピーした高さのまま貼り付ける。
        """
        if self._clip is None:
            return
        track = self._state.track_id if pitch is None else self._state.input_track(pitch)
        if track is None:
            self._state.refused.emit(NO_TRACK)
            return
        first = min(self._clip.notes, key=lambda note: (note.start, note.pitch))
        unit = self._state.snap or 1
        start = int(tick // unit * unit)
        self._state.activate(track)
        pitch = first.pitch if pitch is None else pitch
        if self.add([shifted(note, start, pitch - first.pitch) for note in self._clip.notes]):
            self._state.sounded.emit(pitch)

    def duplicate(self) -> None:
        """選択範囲の直後へ複製する。拍がずれないよう、範囲はスナップの単位に広げる。"""
        notes = self._state.selected_notes()
        if notes:
            unit = self._state.snap or 1
            first = min(note["start"] for note in notes) // unit * unit
            last = -(-max(note["start"] + note["length"] for note in notes) // unit) * unit
            self.add([placed(note, last - first) for note in notes])

    def remember(self, length: int, velocity: int) -> None:
        self.length, self.velocity = length, velocity


def placed(note: Note, ticks: int = 0, semitones: int = 0, longer: int = 0) -> Placement:
    phrase = {name: note[name] for name in PHRASE_FIELDS if name in note}
    if "glide_from" in phrase:
        phrase["glide_from"] += semitones
    return Placement(
        note["start"] + ticks,
        note["length"] + longer,
        note["pitch"] + semitones,
        note["velocity"],
        phrase,
    )


def shifted(note: Placement, ticks: int, semitones: int = 0) -> Placement:
    phrase = dict(note.phrase)
    if "glide_from" in phrase:
        phrase["glide_from"] += semitones
    return replace(
        note, start=note.start + ticks, pitch=note.pitch + semitones, phrase=phrase
    )
