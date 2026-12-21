"""打楽器と効果音の素材。A4 で鳴らすと、素材のままの高さになる。

116～128 は General MIDI の音色番号、129 からはドラムセットとする。
"""

import numpy as np

from instruments import sound
from waves import Wave, band_noise

NATURAL = 440.0
# 音量の変化。素材の中で消えるため、離した後の余韻だけを決める
ONCE = (0, 0, 1, 0.3)
RING = (0, 0, 1, 1.0)


def shot(rate, seconds, create, seed):
    """1 回だけ鳴る素材を作る。"""
    count = round(rate * seconds / 16) * 16
    times = np.arange(count) / rate
    random = np.random.default_rng(seed)
    output = create(times, lambda low, high: band_noise(random, count, rate, low, high))
    # 切れ目の雑音を避ける
    fade = rate // 50
    output[-fade:] *= np.linspace(1, 0, fade)
    return Wave(output, rate, NATURAL)


def looped(rate, size, create, seed):
    """継ぎ目のない、長いループだけの素材を作る。create は、ループの中の位置（0～1）から波形を作る。"""
    random = np.random.default_rng(seed)
    turns = np.arange(size) / size
    output = create(turns, lambda low, high: band_noise(random, size, rate, low, high))
    return Wave(np.concatenate([output[-64:], output]), rate, NATURAL, (64, 64 + size))


def tone(t, frequency):
    return np.sin(2 * np.pi * frequency * t)


def sweep(t, high, low, tau):
    """high から low へ下がる正弦波を返す。"""
    return np.sin(2 * np.pi * (low * t + (high - low) * tau * (1 - np.exp(-t / tau))))


def fall(t, tau):
    return np.exp(-t / tau)


def metal(t, frequencies):
    """整数でない比の矩形波を重ねた、金属の響きを返す。"""
    return sum(np.sign(np.sin(2 * np.pi * f * t + f)) for f in frequencies) / len(frequencies)


# ---- 音階を付けない楽器 ----


@sound(116, ONCE)
def woodblock():
    return shot(
        16000, 0.12,
        lambda t, n: tone(t, 860) * fall(t, 0.02) + 0.6 * tone(t, 1530) * fall(t, 0.011)
        + 0.12 * n(800, 4000) * fall(t, 0.003), 1,
    )  # fmt: skip


@sound(117, RING)
def taiko():
    return shot(
        11000, 0.7,
        lambda t, n: sweep(t, 120, 68, 0.04) * fall(t, 0.17) + 0.35 * sweep(t, 220, 150, 0.03) * fall(t, 0.06)
        + 0.3 * n(120, 1500) * fall(t, 0.018), 2,
    )  # fmt: skip


@sound(118, RING)
def melodic_tom():
    return shot(
        12000, 0.5,
        lambda t, n: sweep(t, 230, 118, 0.04) * fall(t, 0.13) + 0.3 * sweep(t, 390, 220, 0.03) * fall(t, 0.05)
        + 0.16 * n(300, 4000) * fall(t, 0.012), 3,
    )  # fmt: skip


@sound(119, RING)
def synth_drum():
    return shot(
        12000, 0.45,
        lambda t, n: np.tanh(1.6 * sweep(t, 620, 85, 0.07)) * fall(t, 0.13) + 0.1 * n(1000, 4500) * fall(t, 0.02), 4,
    )  # fmt: skip


def cymbal(t, n, body, tail):
    ring = 0.45 * n(2800, 6000) + 0.35 * metal(t, (311, 467, 583, 811, 1033, 1361)) * n(100, 6000)
    return ring * (0.55 * fall(t, body) + 0.45 * fall(t, tail))


@sound(120, ONCE)
def reverse_cymbal():
    wave = shot(15000, 1.1, lambda t, n: cymbal(t, n, 0.12, 0.45), 5)
    return Wave(wave.samples[::-1].copy(), wave.rate, wave.root)


# ---- 効果音 ----


@sound(121, ONCE)
def fret_noise():
    def create(t, n):
        squeak = tone(t, 1500 + 2600 * t) + 0.5 * tone(t, 3000 + 5200 * t)
        return (0.5 * squeak + 0.4 * n(1500, 5500)) * np.sin(np.pi * np.clip(t / 0.22, 0, 1)) ** 1.5

    return shot(16000, 0.24, create, 6)


@sound(122, ONCE)
def breath_noise():
    return shot(14000, 0.5, lambda t, n: n(700, 4500) * np.minimum(1, t / 0.05) * fall(t, 0.14), 7)


@sound(123, (0.4, 0, 1, 0.8))
def seashore():
    def create(turns, n):
        swell = (0.5 - 0.5 * np.cos(2 * np.pi * turns)) ** 1.5
        return n(150, 900) * (0.35 + 0.4 * swell) + n(900, 2900) * (0.08 + 0.7 * swell)

    return looped(8000, 20480, create, 8)


@sound(124, (0, 0, 1, 0.05))
def bird_tweet():
    calls = (
        (0.02, 0.07, 3000, 4600), (0.13, 0.07, 3200, 4700), (0.24, 0.05, 4800, 3500),
        (0.33, 0.16, 3600, 4300), (0.62, 0.06, 4500, 3200), (0.71, 0.09, 3100, 4600),
    )  # fmt: skip

    def create(turns, _):
        t = turns * 0.96
        output = np.zeros(len(t))
        for start, length, first, last in calls:
            since = np.clip((t - start) / length, 0, 1)
            turn = 2 * np.pi * length * (first * since + (last - first) * since**2 / 2)
            output += np.sin(turn + 1.5 * tone(t, 28)) * np.sin(np.pi * since) ** 1.2
        return output

    return looped(12800, 12288, create, 9)


@sound(125, (0, 0, 1, 0.08))
def telephone_ring():
    def create(turns, _):
        t = turns * 0.8
        strike = np.abs(np.sin(np.pi * 20 * t)) ** 0.5 * np.clip((0.56 - t) / 0.03, 0, 1)
        return strike * sum(level * tone(t, f) for f, level in ((1250, 1), (1500, 0.8), (2810, 0.5), (3730, 0.35)))

    return looped(12800, 10240, create, 10)


@sound(126, (0.15, 0, 1, 0.3))
def helicopter():
    def create(turns, n):
        phase = turns * 8 % 1
        beat = np.exp(-phase / 0.16) * np.minimum(1, phase / 0.03)
        return n(60, 500) * beat * 1.2 + n(500, 2800) * (0.08 + 0.3 * beat) + 0.12 * tone(turns, 96)

    return looped(8000, 5120, create, 11)


@sound(127, (0.15, 0, 1, 0.4))
def applause():
    def create(turns, n):
        random = np.random.default_rng(127)
        size = len(turns)
        gate = np.full(size, 0.12)
        for place in random.integers(0, size, 90):
            gate[(place + np.arange(500)) % size] += random.uniform(0.3, 1) * np.exp(-np.arange(500) / 70)
        return n(700, 4500) * gate

    return looped(12000, 14336, create, 12)


@sound(128, RING)
def gunshot():
    def create(t, n):
        blast = n(80, 5000) * fall(t, 0.035) + 0.5 * n(60, 1200) * fall(t, 0.16)
        return np.tanh(2.5 * (blast + 0.7 * sweep(t, 180, 45, 0.03) * fall(t, 0.08)))

    return shot(14000, 0.8, create, 13)


# ---- ドラムセット ----


@sound(129, ONCE)
def kick():
    return shot(
        12000, 0.26,
        lambda t, n: np.tanh(1.5 * sweep(t, 210, 52, 0.022)) * fall(t, 0.085) + 0.22 * n(900, 4500) * fall(t, 0.004), 20,
    )  # fmt: skip


@sound(130, ONCE)
def snare():
    return shot(
        16000, 0.3,
        lambda t, n: 0.7 * sweep(t, 260, 185, 0.02) * fall(t, 0.055) + 0.35 * tone(t, 331) * fall(t, 0.035)
        + 0.33 * n(1200, 6000) * fall(t, 0.075), 21,
    )  # fmt: skip


@sound(131, ONCE)
def rim():
    return shot(
        16000, 0.09,
        lambda t, n: tone(t, 480) * fall(t, 0.012) + 0.9 * tone(t, 1720) * fall(t, 0.008)
        + 0.25 * n(1500, 6000) * fall(t, 0.004), 22,
    )  # fmt: skip


def hat(seconds, tau, seed):
    def create(t, n):
        ring = metal(t, (540, 800, 1047, 1481, 2113, 3170)) * n(3000, 6500)
        return (0.5 * n(5200, 6900) + 0.5 * ring) * fall(t, tau)

    return shot(18000, seconds, create, seed)


@sound(132, ONCE)
def closed_hat():
    return hat(0.1, 0.022, 23)


@sound(133, ONCE)
def pedal_hat():
    return hat(0.14, 0.035, 24)


@sound(134, (0, 0, 1, 0.06))
def open_hat():
    return hat(0.45, 0.14, 25)


@sound(135, RING)
def crash():
    return shot(16000, 1.3, lambda t, n: cymbal(t, n, 0.09, 0.4), 26)


@sound(136, RING)
def ride():
    def create(t, n):
        ping = (tone(t, 2410) + tone(t, 3170) + tone(t, 4310)) / 3
        return 0.35 * ping * fall(t, 0.09) + 0.45 * cymbal(t, n, 0.03, 0.28)

    return shot(16000, 0.8, create, 27)


@sound(137, RING)
def tom():
    return shot(
        13000, 0.42,
        lambda t, n: sweep(t, 215, 140, 0.03) * fall(t, 0.11) + 0.35 * sweep(t, 350, 240, 0.03) * fall(t, 0.05)
        + 0.2 * n(500, 4900) * fall(t, 0.01), 28,
    )  # fmt: skip


@sound(138, RING)
def concert_drum():
    return shot(
        9000, 0.9,
        lambda t, n: sweep(t, 85, 54, 0.06) * fall(t, 0.24) + 0.4 * sweep(t, 140, 96, 0.05) * fall(t, 0.1)
        + 0.22 * n(60, 700) * fall(t, 0.03), 29,
    )  # fmt: skip


@sound(139, ONCE)
def cowbell():
    return shot(
        16000, 0.28,
        lambda t, n: (0.6 * metal(t, (562,)) + 0.5 * metal(t, (845,))) * (0.6 * fall(t, 0.018) + 0.4 * fall(t, 0.08)), 30,
    )  # fmt: skip


@sound(140, ONCE)
def shaker():
    return shot(16000, 0.11, lambda t, n: n(3800, 6000) * np.minimum(1, t / 0.022) ** 2 * fall(t, 0.025), 31)


@sound(141, ONCE)
def conga():
    return shot(
        13000, 0.3,
        lambda t, n: sweep(t, 330, 290, 0.02) * fall(t, 0.075) + 0.3 * tone(t, 610) * fall(t, 0.025)
        + 0.2 * n(600, 4500) * fall(t, 0.007), 32,
    )  # fmt: skip


@sound(142, ONCE)
def claves():
    return shot(16000, 0.1, lambda t, n: tone(t, 2480) * fall(t, 0.022) + 0.1 * n(2000, 6000) * fall(t, 0.002), 33)


@sound(143, ONCE)
def clap():
    def create(t, n):
        hits = ((0, 0.005), (0.011, 0.005), (0.022, 0.05))
        return n(900, 4500) * sum((t >= at) * fall(np.maximum(0, t - at), tau) for at, tau in hits)

    return shot(16000, 0.26, create, 34)


@sound(144, ONCE)
def tambourine():
    def create(t, n):
        ring = 0.6 * n(5000, 6500) + 0.4 * metal(t, (3100, 4370, 5230)) * n(2000, 6500)
        return ring * (0.6 * fall(t, 0.015) + 0.4 * fall(t, 0.07))

    return shot(17000, 0.24, create, 35)
