"""続けて読む音。効果の計算に使う過去の音を覚えておき、読み進めるたびに計算し直さない。"""

from collections.abc import Callable, Sequence

import numpy as np
from numpy.typing import NDArray

from retro_music_master.song.document import Song
from retro_music_master.song.fields import EFFECTS
from retro_music_master.synthesis.effects import PART, create_effect, effect_lengths
from retro_music_master.synthesis.timeline import Line, Timeline

type Samples = NDArray[np.float64]


class Stream:
    """いくつかのトラックを重ねた音。

    続きを読むと速い。離れた位置も読めるが、効果の響きの長さだけ前から計算し直す。
    """

    def __init__(
        self,
        song: Song,
        timeline: Timeline,
        lines: Sequence[Line],
        dry: Callable[[Line, int, int], Samples],
    ) -> None:
        self._lines = list(lines)
        self._dry = dry
        names = [name for name in EFFECTS if any(line.track[name] for line in lines)]
        # 行は覚えておく音、列はトラックとする。最初の行は、元の音を重ねたものとする
        sends = [[line.track[name] ** 2 for line in lines] for name in names]
        if len(lines) == 1:
            # 1つのトラックでは、どの効果にも元の音を大きさだけ変えて送る
            self._mix = [[1.0]]
            self._effects = [
                (create_effect(name, song, timeline), 0, gains[0])
                for name, gains in zip(names, sends, strict=True)
            ]
        else:
            self._mix = [[1.0] * len(lines), *sends]
            self._effects = [
                (create_effect(name, song, timeline), row, 1.0)
                for row, name in enumerate(names, 1)
            ]
        lengths = effect_lengths(song, timeline.sample_rate)
        # 畳み込みの区切りも計算し直せるように、余裕を加える
        self._depth = max((lengths[name] for name in names), default=0) + 2 * PART
        self._history = np.zeros((len(self._mix), 2, 0), np.float32)
        # 覚えている範囲。前の端が、配列の先頭に当たる
        self._first = self._last = 0

    def read(
        self, start: int, count: int, canceled: Callable[[], bool] = lambda: False
    ) -> Samples | None:
        """start から count 標本の、左右の音を2行で返す。canceled が真を返せば、None を返す。"""
        if not self._effects:
            output = np.zeros((2, count))
            for line in self._lines:
                if canceled():
                    return None
                output += self._dry(line, start, count)
            return output
        stop = start + count
        last = max(effect.after(stop) for effect, _, _ in self._effects)
        if not self._fill(start - self._depth, last, canceled):
            return None
        output = self._past(0, start, stop).astype(np.float64)
        for effect, row, gain in self._effects:
            wet = effect.read(lambda a, b, row=row: self._past(row, a, b), start, stop)
            output += wet * gain
        return output

    def _fill(self, first: int, last: int, canceled: Callable[[], bool]) -> bool:
        """first から last までの音を覚える。続きなら、足りない部分だけを計算する。"""
        if not self._first <= first <= self._last:
            self._first = self._last = first
        if last <= self._last:
            return True
        # 曲頭より前は無音とする
        begin = min(max(self._last, 0), last)
        added = np.zeros((len(self._mix), 2, last - self._last))
        for line, weights in zip(self._lines, zip(*self._mix, strict=True), strict=True):
            if canceled():
                return False
            if begin < last:
                samples = self._dry(line, begin, last - begin)
                for target, weight in zip(added, weights, strict=True):
                    if weight:
                        target[:, begin - self._last :] += samples * weight
        if last - self._first > self._history.shape[2]:
            # 読むたびに動かさずに済むよう、2倍の長さを確保し、使い切ったら古い音を捨てる
            kept = self._history[:, :, first - self._first : self._last - self._first].copy()
            if 2 * (last - first) > self._history.shape[2]:
                self._history = np.zeros((len(self._mix), 2, 2 * (last - first)), np.float32)
            self._history[:, :, : kept.shape[2]] = kept
            self._first = first
        self._history[:, :, self._last - self._first : last - self._first] = added
        self._last = last
        return True

    def _past(self, row: int, first: int, last: int) -> Samples:
        return self._history[row, :, first - self._first : last - self._first]
