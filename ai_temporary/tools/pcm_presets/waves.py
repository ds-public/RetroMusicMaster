"""PCM のプリセット音色に使う波形を、計算だけで作る。録音した素材は使わない。

16 ビット時代の家庭用ゲーム機に近づけるため、低いサンプルレート、短いループ、4 ビットの
ADPCM（16 標本ごとに、倍率と予測の方法を選ぶ方式）による劣化を、わざと残す。
"""

import math
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

BLOCK = 16
# 予測の方法ごとの、1 つ前と 2 つ前の標本に掛ける値
_FILTERS = ((0, 0), (15 / 16, 0), (61 / 32, -15 / 16), (115 / 64, -13 / 16))
_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def hertz(note: str) -> float:
    number = _NAMES.index(note[:-1]) + 12 * int(note[-1]) + 12
    return 440 * 2 ** ((number - 69) / 12)


def keeps_time(place: int, rate: int) -> bool:
    """RetroSoundMaster が 0.1 ミリ秒の単位に丸めても、同じ標本を指すかを返す。

    1 標本でもずれると、短いループでは音程が変わる。
    """
    return round(round(place / rate, 4) * rate) == place


@dataclass
class Wave:
    """1 つの素材。loop は標本の番号で、ない場合は 1 回だけ鳴らす。"""

    samples: np.ndarray
    rate: int
    root: float
    loop: tuple[int, int] | None = None


def compress(samples: np.ndarray, loop_start: int | None) -> np.ndarray:
    """4 ビットの ADPCM に縮めて戻した波形を返す。長さは 16 の倍数とする。"""
    source = np.round(samples * 32767)
    output = np.zeros(len(source))
    one = two = 0.0
    for start in range(0, len(source), BLOCK):
        block = source[start : start + BLOCK]
        best = None
        # 先頭とループの始まりでは、前の標本に頼らない
        choices = _FILTERS[:1] if start in (0, loop_start) else _FILTERS
        for first, second in choices:
            for shift in range(13):
                step, a, b, total, decoded = 2.0**shift, one, two, 0.0, []
                for value in block:
                    guess = a * first + b * second
                    code = min(7, max(-8, round((value - guess) / step)))
                    result = min(32767, max(-32768, guess + code * step))
                    total += (value - result) ** 2
                    if best is not None and total >= best[0]:
                        break
                    decoded.append(result)
                    a, b = result, a
                else:
                    best = (total, decoded)
        output[start : start + BLOCK] = best[1]
        one, two = best[1][-1], best[1][-2]
    return output / 32768


@dataclass
class Voice:
    """倍音と雑音を重ねる素材。pre 秒の出だしの後に、periods 周期のループが続く。"""

    root: str
    period: int = 64
    periods: int = 1
    pre: float = 0.2
    seed: int = 1
    parts: list = field(default_factory=list)
    noises: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.frequency = hertz(self.root)
        self.rate = round(self.frequency * self.period)
        self.random = np.random.default_rng(self.seed)
        self.size = self.period * self.periods
        self.start = max(BLOCK, math.ceil(self.pre * self.rate / BLOCK) * BLOCK)
        while not all(keeps_time(place, self.rate) for place in (self.start, self.start + self.size)):
            self.start += BLOCK

    def part(
        self, ratio: float, level: float, first: float | None = None, tau: float = 0.08,
        rise: float = 0.004, phase: float | None = None,
    ) -> None:  # fmt: skip
        """first から level へ、tau 秒の速さで変わる倍音を加える。"""
        # ループの継ぎ目が合うよう、周期に収まる高さへ寄せる
        ratio = max(1, round(ratio * self.periods)) / self.periods
        if ratio * self.frequency < 0.46 * self.rate:
            angle = self.random.uniform(0, 2 * math.pi) if phase is None else phase
            self.parts.append((ratio, level, level if first is None else first, tau, rise, angle))

    def noise(self, low: float, high: float, level: float, tau: float | None = None, rise: float = 0.0) -> None:
        """tau があれば出だしだけ、なければ鳴り続ける雑音を加える。"""
        self.noises.append((low, high, level, tau, rise))

    def build(self, shape: Callable[[np.ndarray], np.ndarray] | None = None) -> Wave:
        count = self.start + self.size
        # 音を変える処理の折り返しを減らすため、細かく計算してから間引く
        scale = 4 if shape else 1
        margin = 256
        total = (count + margin) * scale
        times = np.arange(total) / (self.rate * scale)
        begin = self.start / self.rate
        # ループの始まりまでに、変化を終える
        settle = np.clip((begin - times) / (0.25 * begin), 0, 1)
        settle = settle * settle * (3 - 2 * settle)
        output = np.zeros(total)
        for ratio, level, first, tau, rise, angle in self.parts:
            gain = level + (first - level) * np.exp(-times / tau) * settle
            if rise:
                gain = gain * (1 - np.exp(-times / rise) * settle)
            turns = ratio * np.arange(total) / (self.period * scale)
            output += gain * np.sin(2 * np.pi * turns + angle)
        for low, high, level, tau, rise in self.noises:
            size = self.size * scale if tau is None else total
            sound = band_noise(self.random, size, self.rate * scale, low, high) * level
            if tau is None:
                sound = np.resize(np.roll(sound, self.start * scale % size), total)
                sound = sound * (1 - np.exp(-times / rise) * settle) if rise else sound
            else:
                gain = np.exp(-times / tau) * settle
                sound = sound * (gain * (1 - np.exp(-times / rise)) if rise else gain)
            output += sound
        if shape:
            output = decimate(shape(output / np.abs(output).max()), scale)
        output = output[:count]
        # 鳴り始めの雑音を避ける
        output[:8] *= np.arange(8) / 8
        # 聞こえない直流の成分を除く
        output -= output[self.start :].mean() * np.minimum(1, np.arange(count) / 64)
        return Wave(output, self.rate, self.frequency, (self.start, count))


def band_noise(random: np.random.Generator, size: int, rate: float, low: float, high: float) -> np.ndarray:
    """low～high Hz の雑音を、実効値 1 で返す。端どうしは滑らかにつながる。"""
    spectrum = np.fft.rfft(random.standard_normal(size))
    places = np.fft.rfftfreq(size, 1 / rate)
    width = max(20.0, low * 0.3)
    gain = np.clip((places - low + width) / width, 0, 1) * np.clip((high * 1.3 - places) / (high * 0.3), 0, 1)
    sound = np.fft.irfft(spectrum * gain, size)
    return sound / max(1e-9, np.sqrt(np.mean(sound**2)))


def decimate(samples: np.ndarray, scale: int) -> np.ndarray:
    count = 16 * scale + 1
    places = np.arange(count) - count // 2
    kernel = np.sinc(places / scale * 0.9) * np.hanning(count + 2)[1:-1]
    return np.convolve(samples, kernel / kernel.sum(), "same")[::scale]


def finish(wave: Wave, peak: float = 0.94) -> Wave:
    """音量を揃え、ADPCM の劣化を付ける。"""
    samples = wave.samples
    size = len(samples)
    if wave.loop is None and size % BLOCK:
        samples = np.concatenate([samples, np.zeros(BLOCK - size % BLOCK)])
    samples = samples / np.abs(samples).max() * peak
    return Wave(compress(samples, wave.loop and wave.loop[0]), wave.rate, wave.root, wave.loop)
