"""小節・拍・秒と tick の換算。"""

import re
from bisect import bisect_right
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

QUARTER = 480
_WHOLE = QUARTER * 4
_POSITION = re.compile(r"([0-9]{1,9}):([0-9]{1,9})(?::([0-9]{1,9}))?")


class PositionRangeError(ValueError):
    """書き方は正しいが、その拍子には存在しない位置。"""


def beat_length(meter: Mapping[str, int]) -> int:
    return _WHOLE // meter["unit"]


def bar_length(meter: Mapping[str, int]) -> int:
    return meter["beats"] * beat_length(meter)


class Meters:
    """拍子の変更点から、小節と拍の位置を求める。変更点は検証済みで、順に並ぶものとする。"""

    def __init__(self, changes: Sequence[Mapping[str, int]]) -> None:
        self._changes = list(changes)
        self._starts = [change["start"] for change in changes]
        self._bars = [1]
        for previous, change in zip(self._changes, self._changes[1:], strict=False):
            passed = (change["start"] - previous["start"]) // bar_length(previous)
            self._bars.append(self._bars[-1] + passed)

    def locate(self, tick: int) -> tuple[int, int, int]:
        """小節、拍（どちらも1から）、拍の中の tick を返す。"""
        index = bisect_right(self._starts, tick) - 1
        meter = self._changes[index]
        bars, rest = divmod(tick - meter["start"], bar_length(meter))
        beat, rest = divmod(rest, beat_length(meter))
        return self._bars[index] + bars, beat + 1, rest

    def text(self, tick: int) -> str:
        bar, beat, rest = self.locate(tick)
        return f"{bar}:{beat}:{rest}" if rest else f"{bar}:{beat}"

    def bar_start(self, bar: int) -> int:
        index = bisect_right(self._bars, bar) - 1
        meter = self._changes[index]
        return meter["start"] + (bar - self._bars[index]) * bar_length(meter)

    def bar_end(self, tick: int) -> int:
        """tick 以降で最初の小節線を返す。"""
        bar, beat, rest = self.locate(tick)
        return tick if beat == 1 and rest == 0 else self.bar_start(bar + 1)

    def beats(self, start: int, end: int) -> list[int]:
        """1つの小節の中で、start 以上 end 未満にある拍の先頭を返す。"""
        meter = self._changes[bisect_right(self._starts, start) - 1]
        length = beat_length(meter)
        first = meter["start"] + -(-(start - meter["start"]) // length) * length
        return list(range(first, end, length))

    def parse(self, text: str) -> int:
        """「小節:拍」または「小節:拍:tick」を tick にする。"""
        match = _POSITION.fullmatch(text)
        if not match:
            raise ValueError(f"位置として読めません: {text}（例: 720、1:2、1:2:240）")
        bar, beat, rest = (int(part or 0) for part in match.groups())
        if bar < 1:
            raise PositionRangeError("小節は1から数えます。")
        start = self.bar_start(bar)
        meter = self._changes[bisect_right(self._starts, start) - 1]
        if not 1 <= beat <= meter["beats"]:
            raise PositionRangeError(f"{bar}小節目の拍は1〜{meter['beats']}です。")
        if rest >= beat_length(meter):
            raise PositionRangeError(f"{bar}小節目の1拍は{beat_length(meter)} tick です。")
        return start + (beat - 1) * beat_length(meter) + rest


class Tempos:
    """テンポの変更点から、曲頭からの秒数を求める。"""

    def __init__(self, changes: Iterable[Mapping[str, Any]]) -> None:
        self._starts: list[int] = []
        self._seconds: list[float] = []
        self._rates: list[float] = []
        for change in changes:
            seconds = self.seconds(change["start"]) if self._starts else 0.0
            self._starts.append(change["start"])
            self._seconds.append(seconds)
            self._rates.append(60 / (change["bpm"] * QUARTER))

    def seconds(self, tick: int) -> float:
        index = bisect_right(self._starts, tick) - 1
        return self._seconds[index] + (tick - self._starts[index]) * self._rates[index]

    def tick(self, seconds: float) -> float:
        """曲頭からの秒数に当たる位置を返す。"""
        index = max(0, bisect_right(self._seconds, seconds) - 1)
        return self._starts[index] + (seconds - self._seconds[index]) / self._rates[index]
