"""小節単位の編集。すべてのトラックの音符と変化曲線を対象とし、テンポと拍子は変えない。"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from retro_music_master.gui.lanes import LANES, VELOCITY, neutral
from retro_music_master.gui.state import State
from retro_music_master.song.curve import Points, value_at
from retro_music_master.song.document import Note, Track
from retro_music_master.song.fields import MAXIMUM_TICK

type _Operations = list[dict[str, Any]]


@dataclass(frozen=True)
class _Clip:
    """コピーした小節。位置は、最初の小節の先頭からの差とする。"""

    # コピーした曲の目印。別の曲では、トラックが対応しないため使わない
    owner: object
    # 小節ごとの長さ
    lengths: tuple[int, ...]
    # トラックごとの、その小節で始まる音符
    notes: Mapping[str, tuple[Note, ...]]
    # トラックごとの曲線。点のない曲線は含めない
    curves: Mapping[str, Mapping[str, Points]]


class BarActions:
    def __init__(self, state: State) -> None:
        self._state = state
        self._clip: _Clip | None = None

    @property
    def can_paste(self) -> bool:
        return self._clip is not None and self._clip.owner is self._state.owner

    def copy(self) -> bool:
        bars = self._state.bars
        if bars is None:
            return False
        self._clip = self._take(*bars)
        return True

    def cut(self) -> None:
        """コピーしてから消す。消せなければ、前にコピーした内容を残す。"""
        before = self._clip
        if self.copy() and not self.delete():
            self._clip = before

    def paste(self, bar: int) -> bool:
        """コピーした小節を、bar から上書きする。"""
        if self._clip is None or not self.can_paste:
            return False
        bars = self._state.bars
        if bars and bars[0] <= bar <= bars[1]:
            self._state.refused.emit("選択中の小節には貼り付けられません。範囲の外を指してください。")
            return False
        return self._place(self._clip, bar)

    def move(self, bar: int) -> bool:
        """選択中の小節を、bar から始まる位置へ動かす。元の場所は空の小節になる。"""
        bars = self._state.bars
        if bars is None or bar == bars[0]:
            return False
        return self._place(self._take(*bars), bar, bars)

    def copy_to(self, bar: int) -> bool:
        """選択中の小節を、bar から始まる位置へ複製する。コピーした内容は変えない。"""
        bars = self._state.bars
        if bars is None or bar == bars[0]:
            return False
        return self._place(self._take(*bars), bar)

    def duplicate(self) -> None:
        """選択中の小節を、すぐ後ろへ複製する。"""
        if self._state.bars:
            self.copy_to(self._state.bars[1] + 1)

    def delete(self) -> bool:
        """選択中の小節の内容を消す。小節は残し、後ろを詰めない。断られた場合は偽を返す。"""
        if self._state.bars is None:
            return False
        start, end = self._state.bar_range(*self._state.bars)
        operations: _Operations = []
        for track in self._state.song["tracks"]:
            names = [note["id"] for note in track["notes"] if start <= note["start"] < end]
            if names:
                operations.append({"op": "remove_notes", "ids": names})
            operations += self._cleared(track, start, end)
        return not operations or self._state.apply(operations) is not None

    def fits(self, bar: int) -> bool:
        """選択中の小節を、bar から置けるかを返す。"""
        return self._state.bars is not None and not self._problem(
            self._lengths(*self._state.bars), bar
        )

    # ---- 内部の処理 ----

    def _lengths(self, first: int, last: int) -> tuple[int, ...]:
        starts = [self._state.meters.bar_start(bar) for bar in range(first, last + 2)]
        return tuple(end - start for start, end in zip(starts, starts[1:], strict=False))

    def _problem(self, lengths: tuple[int, ...], bar: int) -> str:
        """置けない理由を返す。小節の長さが違うと、音符がはみ出すか、拍がずれる。"""
        last = bar + len(lengths) - 1
        if self._state.meters.bar_start(last + 1) > MAXIMUM_TICK:
            return "置ける範囲を超えています。"
        if self._lengths(bar, last) != lengths:
            return "拍子が違うため、小節の長さが合いません。同じ長さの小節を選んでください。"
        return ""

    def _take(self, first: int, last: int) -> _Clip:
        start, end = self._state.bar_range(first, last)
        tracks = self._state.song["tracks"]
        return _Clip(
            self._state.owner,
            self._lengths(first, last),
            {
                track["id"]: tuple(
                    {**note, "start": note["start"] - start}
                    for note in track["notes"]
                    if start <= note["start"] < end
                )
                for track in tracks
            },
            {
                track["id"]: {
                    name: _segment(track[name], start, end) for name in _curves(track) if track[name]
                }
                for track in tracks
            },
        )

    def _place(self, clip: _Clip, bar: int, source: tuple[int, int] | None = None) -> bool:
        """bar からの小節を、clip の内容で置き換えて選択する。source は、移動する元の小節とする。"""
        state = self._state
        problem = self._problem(clip.lengths, bar)
        if problem:
            state.refused.emit(f"変更できません。{problem}")
            return False
        last = bar + len(clip.lengths) - 1
        start, end = state.bar_range(bar, last)
        operations: _Operations = []
        finish = end
        for track in state.song["tracks"]:
            # コピーした後に加えたトラックには、置き換える内容がない
            if track["id"] not in clip.notes:
                continue
            notes = [{**note, "start": note["start"] + start} for note in clip.notes[track["id"]]]
            moved = [note["id"] for note in notes] if source else []
            changes, ends = _replaced(track, notes, moved, start, end)
            if moved:
                shift = start - state.meters.bar_start(source[0]) if source else 0
                move = {"op": "move_notes", "ids": moved, "ticks": shift}
                # 置き換える音符を消した後で動かす
                changes.insert(1 if changes and changes[0]["op"] == "remove_notes" else 0, move)
            operations += changes
            finish = max(finish, ends)
            operations += self._curve_changes(track, clip, start, end, source)
        if operations:
            if state.apply([*state.lengthen(finish), *operations]) is None:
                return False
        state.set_bars((bar, last))
        return True

    def _curve_changes(
        self, track: Track, clip: _Clip, start: int, end: int, source: tuple[int, int] | None
    ) -> _Operations:
        operations = self._cleared(track, *self._state.bar_range(*source)) if source else []
        cleared = {item["path"] for item in operations}
        tone = self._state.content.tones.get(track.get("tone", ""))
        for name in _curves(track):
            points = clip.curves.get(track["id"], {}).get(name)
            if points is None:
                # コピーした時点で点がなければ、元の値にする。今も点がなければ、変える必要はない
                value = neutral(track, tone, name)
                if not track[name] or value is None:
                    continue
                points = [[0, value, "step"]]
            same = bool(track[name]) and _segment(track[name], start, end) == points
            if same and f"{track['id']}.{name}" not in cleared:
                continue
            shifted = [[tick + start, value, join] for tick, value, join in points]
            operations.append(_edit(track, name, start, end, shifted))
        return operations

    def _cleared(self, track: Track, start: int, end: int) -> _Operations:
        """範囲にある曲線の点を消す操作を返す。範囲の外の値は変えず、前後の値を直線で結ぶ。"""
        operations = []
        for name in _curves(track):
            curve = track[name]
            if not any(start <= point[0] < end for point in curve):
                continue
            after = value_at(curve, end, None)
            before = value_at(curve, start - 1, None) if start else after
            if end >= self._state.end:
                # 曲の終わりでは、消した変化の最後の値を残さない
                after = before
            points = [[start, before, "linear"]]
            if after != before:
                points.append([end - 1, after, "step"])
            operations.append(_edit(track, name, start, end, points))
        return operations


def _curves(track: Track) -> list[str]:
    return [name for name in LANES if name != VELOCITY and name in track]


def _edit(track: Track, name: str, start: int, end: int, points: Points) -> dict[str, Any]:
    path = f"{track['id']}.{name}"
    return {"op": "edit_curve", "path": path, "from": start, "to": end, "points": points}


def _segment(curve: Points, start: int, end: int) -> Points:
    """範囲の中だけで同じ値になる点を、範囲の先頭からの差で返す。"""
    inner = [[tick - start, value, join] for tick, value, join in curve if start <= tick < end]
    first, last = value_at(curve, start, None), value_at(curve, end - 1, None)
    if not inner and first == last:
        return [[0, first, "step"]]
    if not inner or inner[0][0] > 0:
        previous = [point[2] for point in curve if point[0] < start]
        inner.insert(0, [0, first, previous[-1] if previous else "step"])
    if inner[-1][0] < end - start - 1 and inner[-1][2] == "linear":
        inner.append([end - start - 1, last, "step"])
    return inner


def _replaced(
    track: Track, notes: list[Note], moved: list[str], start: int, end: int
) -> tuple[_Operations, int]:
    """範囲の音符を notes に置き換える操作と、置いた音符の最後の終わりを返す。

    境目で重なる場合は、前の音符を短くする。moved は、動かして使う音符の ID とする。
    """
    names = set(moved)
    others = [note for note in track["notes"] if note["id"] not in names]
    removed = [note["id"] for note in others if start <= note["start"] < end]
    kept = [note for note in others if not start <= note["start"] < end]
    # 音符と、新しく加えるかの組。長さは複製の側だけを書き換える
    items = [(dict(note), False) for note in kept]
    items += [(dict(note), not moved) for note in notes]
    items.sort(key=lambda item: item[0]["start"])
    shorter = []
    latest: dict[int, tuple[Note, bool]] = {}
    for item in items:
        note = item[0]
        line = 0 if track["mode"] == "mono" else note["pitch"]
        previous = latest.get(line)
        if previous and previous[0]["start"] + previous[0]["length"] > note["start"]:
            previous[0]["length"] = note["start"] - previous[0]["start"]
            if not previous[1]:
                shorter.append({"id": previous[0]["id"], "length": previous[0]["length"]})
        latest[line] = item
    operations: _Operations = []
    if removed:
        operations.append({"op": "remove_notes", "ids": removed})
    if shorter:
        operations.append({"op": "update_notes", "notes": shorter})
    added = [
        {name: value for name, value in note.items() if name != "id"} for note, new in items if new
    ]
    if added:
        operations.append({"op": "add_notes", "track": track["id"], "notes": added})
    placed = [note for note, new in items if new or note["id"] in names]
    return operations, max((note["start"] + note["length"] for note in placed), default=0)
