"""エコー、リバーブ、コーラス。処理の内容は documents/02-Specification.md に示す。

どの効果も、決まった長さの過去の音だけから計算する。途中から計算しても、どの長さに
区切っても、同じ音になる。音は左右の2行で扱う。
"""

import math
from collections.abc import Callable
from functools import lru_cache
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from retro_music_master.song.document import Song, Track
from retro_music_master.song.fields import EFFECTS
from retro_music_master.song.timing import Tempos
from retro_music_master.synthesis.timeline import Timeline

type Samples = NDArray[np.float64]
# 指定した範囲の、効果へ送る音を返す関数
type Source = Callable[[int, int], Samples]

# 畳み込みを区切る長さ
PART = 8192
# コーラスの遅れの中心と最大（秒）。揺れの幅は、最大でもこの差までとする
_CHORUS_DELAY = 0.015
_CHORUS_LONGEST = 0.025
# 響きの高い音が早く減り始める周波数の目安（Hz）
_DARK = 3000
_SEED = 20261220


def effect_lengths(song: Song, sample_rate: int) -> dict[str, int]:
    """効果ごとの、響きの長さを標本数で返す。"""
    echo = song["echo_settings"]
    return {
        "echo": _echo_delay(song, sample_rate) * echo["repeats"],
        "reverb": round(song["reverb_settings"]["time"] * sample_rate),
        "chorus": math.ceil(_CHORUS_LONGEST * sample_rate) + 1,
    }


def longest_effect(track: Track, lengths: dict[str, int]) -> tuple[str | None, int]:
    """トラックが使う効果のうち、最も響きの長いものと、その長さを返す。"""
    used = [(lengths[name], name) for name in EFFECTS if track[name]]
    if not used:
        return None, 0
    length, name = max(used)
    return name, length


class Effect(Protocol):
    """1つの効果。続けて読むと速い。"""

    def after(self, last: int) -> int:
        """last までを計算するために、どの位置までの音が要るかを返す。"""
        ...

    def read(self, source: Source, first: int, last: int) -> Samples: ...


class Echo:
    def __init__(self, song: Song, sample_rate: int) -> None:
        settings = song["echo_settings"]
        self._delay = _echo_delay(song, sample_rate)
        self._gains = [settings["feedback"] ** (2 * n) for n in range(settings["repeats"])]

    def after(self, last: int) -> int:
        return last

    def read(self, source: Source, first: int, last: int) -> Samples:
        output = np.zeros((2, last - first))
        for number, gain in enumerate(self._gains, 1):
            if gain > 0:
                shift = self._delay * number
                output += source(first - shift, last - shift) * gain
        return output


class Chorus:
    def __init__(self, song: Song, timeline: Timeline) -> None:
        settings = song["chorus_settings"]
        self._rate = timeline.sample_rate
        self._depth = settings["depth"] / 1000 * self._rate
        self._origin, self._period = 0, 0
        self._speed = settings["rate"] / self._rate
        if timeline.loops:
            # ループの中で、揺れがちょうど整数回になるようにする
            self._origin, self._period = timeline.loop_start, timeline.loop_length
            self._speed = max(1, round(self._speed * self._period)) / self._period

    def after(self, last: int) -> int:
        return last

    def read(self, source: Source, first: int, last: int) -> Samples:
        longest = math.ceil(_CHORUS_LONGEST * self._rate) + 1
        before = source(first - longest, last)
        times = np.arange(first, last) - self._origin
        # 周ごとに同じ値から求め、計算の誤差で揺れがずれないようにする
        phases = (times % self._period if self._period else times) * self._speed
        sway = self._depth * np.sin(2 * np.pi * phases)
        output = np.empty((2, last - first))
        for channel, sign in ((0, 1), (1, -1)):
            positions = np.arange(longest, longest + last - first) - (
                _CHORUS_DELAY * self._rate + sign * sway
            )
            whole = positions.astype(np.int64)
            part = positions - whole
            samples = before[channel]
            output[channel] = samples[whole] * (1 - part) + samples[whole + 1] * part
        return output


class Reverb:
    """響きの波形を、区切って畳み込む。区切りは、常に曲頭から PART ごとの位置に置く。"""

    def __init__(self, song: Song, sample_rate: int) -> None:
        settings = song["reverb_settings"]
        self._response = _response_parts(settings["time"], settings["brightness"], sample_rate)
        # 直前の区切りの周波数成分。番号を区切りの数で割った余りの位置に置く
        self._inputs = np.zeros(self._response.shape, np.complex64)
        self._number: int | None = None
        self._output = np.zeros((2, PART))

    def after(self, last: int) -> int:
        return -(-last // PART) * PART

    def read(self, source: Source, first: int, last: int) -> Samples:
        output = np.empty((2, last - first))
        for number in range(first // PART, (last - 1) // PART + 1):
            start = number * PART
            begin, end = max(first, start), min(last, start + PART)
            self._advance(source, number)
            output[:, begin - first : end - first] = self._output[:, begin - start : end - start]
        return output

    def _advance(self, source: Source, number: int) -> None:
        if number == self._number:
            return
        count = len(self._response)
        follows = self._number is not None and number == self._number + 1
        for index in range(number if follows else number - count + 1, number + 1):
            part = source((index - 1) * PART, (index + 1) * PART)
            self._inputs[index % count] = np.fft.rfft(part)
        self._number = number
        place = number % count
        # 新しい順に並べた音と、響きの始まりから順に掛け合わせる
        total = np.einsum(
            "jcf,jcf->cf", self._inputs[place::-1], self._response[: place + 1]
        )
        if place + 1 < count:
            total += np.einsum(
                "jcf,jcf->cf", self._inputs[:place:-1], self._response[place + 1 :]
            )
        self._output = np.fft.irfft(total, 2 * PART)[:, PART:]


def create_effect(name: str, song: Song, timeline: Timeline) -> Effect:
    if name == "echo":
        return Echo(song, timeline.sample_rate)
    return Chorus(song, timeline) if name == "chorus" else Reverb(song, timeline.sample_rate)


def _echo_delay(song: Song, sample_rate: int) -> int:
    """繰り返しの間隔を、曲頭のテンポで標本数に直す。"""
    seconds = Tempos(song["tempos"][:1]).seconds(song["echo_settings"]["time"])
    return max(1, round(seconds * sample_rate))


def reverb_response(seconds: float, brightness: float, sample_rate: int) -> Samples:
    """左右の響きの波形を返す。エネルギーの合計は 1 とする。"""
    count = round(seconds * sample_rate)
    # 版が変わっても、同じ値が得られることが決まっている乱数を使う
    noise = np.fft.rfft(np.random.RandomState(_SEED).standard_normal((2, count)))
    frequencies = np.fft.rfftfreq(count, 1 / sample_rate)
    # 周波数を1オクターブごとの山に分け、山ごとに減衰の速さを変える
    centers = 62.5 * 2.0 ** np.arange(9)
    places = np.log2(np.maximum(frequencies, 1) / centers[0])
    times = np.arange(count) / count
    response = np.zeros((2, count))
    for number, center in enumerate(centers):
        weights = np.interp(places, np.arange(len(centers)), np.eye(len(centers))[number])
        speed = (1 + center / _DARK) ** (2 * (1 - brightness))
        response += np.fft.irfft(noise * weights, count) * 10 ** (-3 * speed * times)
    response *= np.minimum((1 - times) * 10, 1)
    return response / np.sqrt(np.sum(response**2, axis=1, keepdims=True))


@lru_cache(maxsize=4)
def _response_parts(
    seconds: float, brightness: float, sample_rate: int
) -> NDArray[np.complex64]:
    response = reverb_response(seconds, brightness, sample_rate)
    count = -(-response.shape[1] // PART)
    padded = np.zeros((2, count * PART))
    padded[:, : response.shape[1]] = response
    parts = padded.reshape(2, count, PART).transpose(1, 0, 2)
    return np.fft.rfft(parts, 2 * PART).astype(np.complex64)
