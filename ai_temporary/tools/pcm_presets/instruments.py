"""音階のある楽器の素材と、音量の変化。番号は General MIDI の音色番号とする。"""

import math
from collections.abc import Callable

import numpy as np

from waves import Voice, Wave, band_noise

# 音量の変化（立ち上がり、減衰、持続、余韻）
HOLD = (0, 0, 1, 0.06)
SOUNDS: dict[int, tuple[Callable[[], Wave], tuple, dict]] = {}


def sound(number, envelope=HOLD, **options):
    def register(create):
        SOUNDS[number] = (create, envelope, options)
        return create

    return register


def vibrato(rate=5.5, depth=0.12, delay=0.25):
    return {"rate": rate, "depth": depth, "delay": delay, "shape": "sine"}


def tremolo(rate=5.5, depth=0.3, delay=0.0):
    return {"rate": rate, "depth": depth, "delay": delay, "shape": "sine"}


def peaks(*items):
    """（中心、幅、強さ）の共鳴を重ねた、周波数ごとの強さを返す関数を作る。"""
    return lambda f: sum(level / (1 + ((f - center) / width) ** 2) for center, width, level in items)


def flat(_):
    return 1.0


def drive(amount):
    return lambda x: np.tanh(x * amount)


# ---- 弦をはじく、打つ音 ----


def plucked(
    root, period=64, slope=1.0, keep=0.35, place=0.13, tau=0.25, body=flat, noise=0.05,
    pre=0.3, pair=0.0, seed=1, shape=None, count=40, band=(800, 5000),
):  # fmt: skip
    """はじく位置で倍音の強さを決め、高い倍音ほど速く消す。keep が大きいほど明るさが残る。"""
    v = Voice(root, period, 64 if pair else 1, pre, seed)
    for k in range(1, count):
        level = abs(math.sin(math.pi * k * place)) / k**slope * body(k * v.frequency) + 1e-4
        steady = level * keep ** ((k - 1) / 3)
        v.part(k, steady, level, tau / k**0.5, 0.0005)
        if pair:
            v.part(k * 2 ** (pair / 1200), steady * 0.7, level * 0.7, tau / k**0.5, 0.0005)
    if noise:
        v.noise(*band, noise, 0.012)
    return v.build(shape)


@sound(1, (0, 2.6, 0, 0.18))
def piano():
    return plucked("C4", 64, 1.15, 0.45, 0.12, 0.3, pair=2.5, band=(300, 2500))


@sound(2, (0, 2.6, 0, 0.18))
def bright_piano():
    return plucked("C4", 64, 0.85, 0.6, 0.12, 0.35, noise=0.06, pair=2.5, band=(500, 4000))


@sound(3, (0, 2.8, 0, 0.15))
def electric_grand():
    body = peaks((900, 900, 1), (3000, 900, 0.5))
    return plucked("C4", 64, 0.9, 0.5, 0.2, 0.4, body, 0.09)


@sound(4, (0, 2.4, 0, 0.15))
def honky_tonk():
    return plucked("C4", 64, 0.9, 0.55, 0.12, 0.3, noise=0.06, pair=22, seed=4)


def struck(root, partials, period=64, periods=64, pre=0.25, noise=0.03, band=(1500, 6000), seed=1):
    """（高さの比、強さ、消える速さ）の並びから、金属や木を打つ音を作る。"""
    v = Voice(root, period, periods, pre, seed)
    for ratio, level, tau in partials:
        v.part(ratio, level * math.exp(-pre / tau), level, tau, 0.0004)
    if noise:
        v.noise(*band, noise, 0.008)
    return v.build()


@sound(5, (0, 2.4, 0, 0.15), tremolo=tremolo(5, 0.2))
def epiano_1():
    return struck("C4", [(1, 1, 3), (2, 0.22, 0.8), (3, 0.1, 0.4), (4, 0.05, 0.2), (7, 0.12, 0.06), (11, 0.05, 0.03)])


@sound(6, (0, 2.8, 0, 0.18))
def epiano_2():
    return struck("C4", [(1, 1, 3), (1.016, 0.4, 3), (2, 0.35, 1), (3, 0.18, 0.7), (14, 0.22, 0.14), (15, 0.1, 0.1)])


@sound(7, (0, 1.4, 0, 0.08))
def harpsichord():
    return plucked("C4", 64, 0.55, 0.72, 0.09, 0.5, noise=0.1, pair=3, band=(2000, 6000))


@sound(8, (0, 1.0, 0, 0.05))
def clavinet():
    body = peaks((900, 500, 1), (2600, 900, 0.9))
    return plucked("C4", 64, 0.6, 0.6, 0.07, 0.25, body, 0.08, shape=drive(1.4))


# ---- 鐘、鉄琴、木琴 ----


@sound(9, (0, 1.3, 0, 0.25))
def celesta():
    return struck("C5", [(1, 1, 2), (4, 0.3, 0.25), (6.3, 0.08, 0.08)], 32, 128)


@sound(10, (0, 1.6, 0, 0.35))
def glockenspiel():
    return struck("C6", [(1, 1, 2), (2.76, 0.4, 0.4), (5.4, 0.25, 0.12)], 16, 256, noise=0.05)


@sound(11, (0, 2.0, 0, 0.4))
def music_box():
    return struck("C5", [(1, 1, 2), (2, 0.15, 1), (5.2, 0.3, 0.2), (3, 0.1, 0.6)], 32, 128, noise=0.06)


@sound(12, (0, 3.0, 0, 0.3), tremolo=tremolo(5.5, 0.35))
def vibraphone():
    return struck("C4", [(1, 1, 4), (4, 0.25, 0.5), (10, 0.08, 0.08)])


@sound(13, (0, 0.8, 0, 0.12))
def marimba():
    return struck("C4", [(1, 1, 1), (3.95, 0.35, 0.07), (9.2, 0.12, 0.02)], noise=0.04, band=(300, 2000))


@sound(14, (0, 0.5, 0, 0.08))
def xylophone():
    return struck("C5", [(1, 1, 0.8), (3, 0.5, 0.08), (6.1, 0.25, 0.04)], 32, 128, noise=0.08)


@sound(15, (0, 4.0, 0, 0.8))
def tubular_bells():
    partials = [
        (0.5, 0.25, 3), (1, 0.7, 3), (1.503, 0.35, 1.5), (2, 0.9, 2),
        (2.72, 0.5, 1.2), (3.38, 0.35, 0.8), (4.1, 0.3, 0.5), (5.95, 0.2, 0.3),
    ]  # fmt: skip
    return struck("C4", partials, periods=128, noise=0.04)


@sound(16, (0, 1.8, 0, 0.35))
def dulcimer():
    return plucked("C4", 64, 0.75, 0.6, 0.11, 0.35, noise=0.09, pair=7, seed=6)


# ---- オルガン、リード ----


def organ(root, bars, rotary=0.0, noise=0.0, click=0.0, shape=None):
    v = Voice(root, 64, 64 if rotary or noise else 2, 0.08)
    for ratio, level in bars:
        v.part(ratio, level)
        if rotary:
            v.part(ratio * 2 ** (rotary / 1200), level * 0.6)
    if click:
        v.noise(1500, 5000, click, 0.006)
    if noise:
        v.noise(500, 4000, noise)
    return v.build(shape)


@sound(17, (0.005, 0, 1, 0.05))
def drawbar_organ():
    return organ("C4", [(0.5, 0.7), (1, 1), (1.5, 0.5), (2, 0.6), (3, 0.25), (4, 0.3)], click=0.05)


@sound(18, (0, 0.5, 0.85, 0.05))
def percussive_organ():
    v = Voice("C4", 64, 2, 0.2)
    for ratio, level in ((0.5, 0.7), (1, 1), (1.5, 0.4)):
        v.part(ratio, level, rise=0.002)
    v.part(3, 0.05, 1.0, 0.07, 0.001)
    v.part(2, 0.2, 0.7, 0.07, 0.001)
    v.noise(1500, 5000, 0.08, 0.006)
    return v.build()


@sound(19, (0.004, 0, 1, 0.05), tremolo=tremolo(6.5, 0.15))
def rock_organ():
    bars = [(0.5, 0.8), (1, 1), (1.5, 0.7), (2, 0.6), (3, 0.5), (4, 0.4), (6, 0.3)]
    return organ("C4", bars, rotary=9, click=0.1, shape=drive(2.2))


@sound(20, (0.04, 0, 1, 0.25))
def church_organ():
    bars = [(0.5, 0.8), (1, 1), (2, 0.8), (3, 0.35), (4, 0.6), (5, 0.12), (6, 0.25), (8, 0.35), (12, 0.1)]
    return organ("C4", bars, rotary=5, noise=0.02)


def reed(root, spectrum, cents=(0,), period=64, periods=64, breath=0.0):
    v = Voice(root, period, periods, 0.12)
    for cent in cents:
        for k in range(1, 40):
            v.part(k * 2 ** (cent / 1200), spectrum(k, k * v.frequency), rise=0.008 + 0.002 * k**0.5)
    if breath:
        v.noise(1000, 5000, breath)
    return v.build()


def bright(slope, body=flat):
    return lambda k, f: body(f) / k**slope


@sound(21, (0.03, 0, 1, 0.08))
def reed_organ():
    return reed("C4", bright(0.9, peaks((600, 700, 1), (2200, 700, 0.35))), (-7, 7), periods=128, breath=0.015)


@sound(22, (0.03, 0, 1, 0.07))
def accordion():
    return reed("C4", bright(0.6, peaks((800, 900, 1), (2600, 900, 0.5))), (-10, 10), periods=128)


@sound(23, (0.025, 0, 1, 0.07), vibrato=vibrato(5.2, 0.1, 0.2), tremolo=tremolo(5.2, 0.15, 0.2))
def harmonica():
    body = peaks((1100, 600, 1), (2900, 700, 0.8))
    return reed("C5", bright(0.35, body), period=32, periods=128, breath=0.03)


@sound(24, (0.03, 0, 1, 0.08))
def bandoneon():
    return reed("C4", bright(0.7, peaks((500, 500, 1), (1700, 600, 0.6))), (-7, 7, 1200), periods=128)


# ---- ギター ----

WOOD = peaks((110, 70, 0.9), (220, 90, 0.8), (480, 250, 0.5), (1500, 1500, 0.4))


@sound(25, (0, 1.6, 0, 0.12))
def nylon_guitar():
    return plucked("C4", 64, 1.1, 0.3, 0.2, 0.18, WOOD, 0.06, band=(300, 1800))


@sound(26, (0, 2.0, 0, 0.12))
def steel_guitar():
    return plucked("C4", 64, 0.7, 0.5, 0.13, 0.35, WOOD, 0.12, band=(1500, 6000))


@sound(27, (0, 1.7, 0, 0.09))
def jazz_guitar():
    return plucked("C4", 64, 1.5, 0.22, 0.28, 0.2, band=(200, 1500))


@sound(28, (0, 2.3, 0, 0.1))
def clean_guitar():
    return plucked("C4", 64, 0.85, 0.42, 0.22, 0.4, peaks((500, 700, 1), (2500, 800, 0.5)))


@sound(29, (0, 0.32, 0, 0.04))
def muted_guitar():
    return plucked("C4", 64, 0.9, 0.12, 0.18, 0.05, noise=0.12, band=(300, 2500), pre=0.15)


@sound(30, (0, 4.5, 0.35, 0.08))
def overdrive_guitar():
    return plucked("C4", 64, 0.8, 0.55, 0.2, 0.4, shape=drive(4))


@sound(31, (0, 7, 0.6, 0.08))
def distortion_guitar():
    # 偶数の倍音も出るよう、上下で違う形に歪ませる
    return plucked("C4", 64, 0.6, 0.7, 0.16, 0.6, noise=0.08, pair=27, shape=lambda x: np.tanh(x * 12 + 0.8))


@sound(32, (0, 1.8, 0, 0.25))
def guitar_harmonics():
    return struck("C5", [(1, 1, 2), (2, 0.35, 0.6), (3, 0.12, 0.3)], 32, 32, noise=0.05)


# ---- 低音 ----


def bass(slope, keep, place, tau, noise, band, body=flat, shape=None):
    return plucked("C2", 128, slope, keep, place, tau, body, noise, shape=shape, count=56, band=band)


@sound(33, (0, 1.1, 0, 0.07))
def acoustic_bass():
    return bass(1.3, 0.25, 0.3, 0.15, 0.07, (150, 1200), peaks((90, 80, 1), (250, 200, 0.6), (900, 500, 0.2)))


@sound(34, (0, 2.0, 0, 0.06))
def finger_bass():
    return bass(1.2, 0.4, 0.22, 0.3, 0.04, (200, 1500))


@sound(35, (0, 2.0, 0, 0.05))
def pick_bass():
    return bass(0.8, 0.55, 0.13, 0.3, 0.12, (900, 3500))


@sound(36, (0.02, 3.5, 0.3, 0.08), vibrato=vibrato(5, 0.12, 0.3))
def fretless_bass():
    v = Voice("C2", 128, 1, 0.25)
    body = peaks((180, 200, 1), (700, 300, 0.5))
    for k in range(1, 24):
        v.part(k, body(k * v.frequency) / k**0.8, rise=0.01 + 0.012 * k**0.5)
    return v.build()


@sound(37, (0, 1.4, 0, 0.05))
def slap_bass_1():
    return bass(0.65, 0.5, 0.1, 0.12, 0.25, (1200, 3000), shape=drive(1.6))


@sound(38, (0, 1.1, 0, 0.04))
def slap_bass_2():
    return bass(0.45, 0.55, 0.06, 0.14, 0.35, (1800, 3100), shape=drive(1.8))


@sound(39, (0, 1.2, 0.3, 0.05))
def synth_bass_1():
    v = Voice("C2", 128, 1, 0.3)
    for k in range(1, 50):
        v.part(k, 0.35 ** ((k - 1) / 4) / k, 1 / k, 0.09, 0, phase=0)
    return v.build()


@sound(40, (0.004, 0, 1, 0.06))
def synth_bass_2():
    v = Voice("C2", 128, 128, 0.1)
    for k in range(1, 40):
        level = 0.75 ** (k / 3) / k
        v.part(k * 2 ** (-7 / 1200), level)
        v.part(k * 2 ** (7 / 1200), level)
    return v.build()


# ---- 弦 ----

VIOLIN = peaks((290, 60, 0.7), (480, 120, 1), (1100, 350, 0.7), (2500, 800, 0.9))
CELLO = peaks((120, 60, 0.7), (240, 90, 1), (600, 250, 0.8), (1700, 700, 0.5))


def bowed(root, body, slope=0.75, period=64, attack=0.03, breath=0.012, seed=1):
    v = Voice(root, period, 64, 0.2, seed)
    for k in range(1, 40):
        v.part(k, body(k * v.frequency) / k**slope, rise=attack * (1 + 0.15 * k**0.5))
    v.noise(1500, 6000, breath)
    v.noise(800, 5000, 0.1, 0.03, 0.01)
    return v.build()


@sound(41, (0.03, 0, 1, 0.1), vibrato=vibrato(5.8, 0.18, 0.2))
def violin():
    return bowed("A4", VIOLIN, 0.65, 40)


@sound(42, (0.04, 0, 1, 0.1), vibrato=vibrato(5.4, 0.16, 0.25))
def viola():
    return bowed("C4", peaks((230, 60, 0.7), (380, 110, 1), (850, 300, 0.7), (2000, 700, 0.6)))


@sound(43, (0.04, 0, 1, 0.12), vibrato=vibrato(5.2, 0.15, 0.3))
def cello():
    return bowed("C3", CELLO, 0.7, 96)


@sound(44, (0.05, 0, 1, 0.12))
def contrabass():
    return bowed("C2", peaks((70, 40, 0.8), (160, 80, 1), (400, 200, 0.7), (1100, 500, 0.35)), 0.75, 128, 0.04)


def ensemble(root, body, slope, cents, attack=0.06, breath=0.0, seed=1):
    """少しずつ高さの違う音を重ね、合奏や合唱のうねりを作る。"""
    v = Voice(root, 64, 128, 0.3, seed)
    for cent in cents:
        for k in range(1, 36):
            v.part(k * 2 ** (cent / 1200), body(k * v.frequency) / k**slope, rise=attack)
    if breath:
        v.noise(1500, 6000, breath)
    return v.build()


@sound(45, (0.01, 0, 1, 0.1), tremolo=tremolo(13, 0.55))
def tremolo_strings():
    return ensemble("C4", VIOLIN, 0.65, (-14, 0, 14), 0.01, 0.03, 3)


@sound(46, (0, 0.42, 0, 0.09))
def pizzicato():
    return plucked("C4", 64, 1.1, 0.2, 0.25, 0.06, VIOLIN, 0.1, band=(300, 2500), pre=0.18)


@sound(47, (0, 1.9, 0, 0.5))
def harp():
    return plucked("C4", 64, 1.4, 0.3, 0.45, 0.25, noise=0.04, band=(300, 2000))


@sound(48, (0, 1.5, 0, 0.35))
def timpani():
    partials = [(1, 1, 1.5), (1.504, 0.5, 0.7), (1.99, 0.35, 0.4), (2.44, 0.25, 0.25), (0.6, 0.4, 0.08)]
    return struck("C3", partials, 80, 64, noise=0.25, band=(100, 900))


@sound(49, (0.05, 0, 1, 0.2))
def strings():
    return ensemble("C4", VIOLIN, 0.7, (-27, -14, 0, 14, 27), 0.04, 0.012)


@sound(50, (0.22, 0, 1, 0.4))
def slow_strings():
    body = peaks((300, 250, 1), (900, 500, 0.7), (2300, 700, 0.3))
    return ensemble("C4", body, 0.8, (-27, -14, 0, 14, 27), 0.1, seed=5)


@sound(51, (0.05, 0, 1, 0.2))
def synth_strings_1():
    return ensemble("C4", flat, 0.95, (-14, 0, 14), 0.03, seed=2)


@sound(52, (0.12, 0, 1, 0.3))
def synth_strings_2():
    return ensemble("C4", peaks((0, 1100, 1)), 0.9, (-14, 0, 14), 0.05, seed=6)


# ---- 声 ----

AH = peaks((730, 110, 1), (1150, 130, 0.8), (2650, 220, 0.35), (3500, 300, 0.2))
OO = peaks((330, 90, 1), (850, 120, 0.4), (2400, 250, 0.08))


@sound(53, (0.08, 0, 1, 0.25), vibrato=vibrato(5, 0.1, 0.3))
def choir_aahs():
    return ensemble("C4", AH, 0.35, (-27, -14, 0, 14), 0.05, 0.03)


@sound(54, (0.07, 0, 1, 0.25), vibrato=vibrato(5, 0.1, 0.3))
def voice_oohs():
    return ensemble("C4", OO, 0.3, (-14, 0, 14), 0.05, 0.02, 8)


@sound(55, (0.06, 0, 1, 0.25))
def synth_voice():
    return ensemble("C4", peaks((550, 130, 1), (1000, 200, 0.6), (2600, 300, 0.3)), 0.5, (-7, 7), 0.04, 0.02)


@sound(56, (0, 0, 1, 0.12))
def orchestra_hit():
    rate, count = 14000, 10400
    times = np.arange(count) / rate
    random = np.random.default_rng(56)
    output = np.zeros(count)
    body = peaks((700, 900, 1), (2200, 900, 0.7))
    # 音域の広いオクターブと 5 度を、弦と金管で一斉に鳴らす
    for ratio, level in ((0.25, 0.8), (0.5, 1), (0.75, 0.4), (1, 1), (1.5, 0.5), (2, 0.7), (3, 0.25)):
        for cent in (-13, 0, 12):
            base = 261.63 * ratio * 2 ** (cent / 1200)
            for k in range(1, int(6200 / base) + 1):
                wave = np.sin(2 * np.pi * k * base * times + random.uniform(0, 6.3))
                output += level * body(k * base) / k**0.7 * wave
    output /= np.abs(output).max()
    output += 0.35 * band_noise(random, count, rate, 80, 2500) * np.exp(-times / 0.05)
    return Wave(output * np.minimum(1, times / 0.006) * np.exp(-times / 0.24), rate, 261.63)


# ---- 金管 ----


def brass(root, body, slope=0.6, period=64, late=0.006, breath=0.01, cents=(0,)):
    """高い倍音ほど遅れて立ち上がる。"""
    v = Voice(root, period, 128 if len(cents) > 1 else 64, 0.25)
    for cent in cents:
        for k in range(1, 40):
            level = body(k * v.frequency) / k**slope
            v.part(k * 2 ** (cent / 1200), level, level * (1.25 if k > 2 else 1), 0.05, 0.02 + late * k)
    if breath:
        v.noise(800, 4000, breath)
    v.noise(300, 2500, 0.08, 0.02, 0.005)
    return v.build()


@sound(57, (0.01, 0.4, 0.88, 0.06), vibrato=vibrato(5.4, 0.08, 0.35))
def trumpet():
    return brass("C5", peaks((1200, 700, 1), (2600, 1000, 0.6)), 0.35, 32)


@sound(58, (0.015, 0.4, 0.88, 0.07))
def trombone():
    return brass("C4", peaks((520, 450, 1), (1500, 700, 0.55)), 0.5)


@sound(59, (0.02, 0.4, 0.88, 0.07))
def tuba():
    return brass("C2", peaks((180, 170, 1), (420, 250, 0.35)), 0.55, 128, 0.004)


@sound(60, (0.01, 0.4, 0.9, 0.06))
def muted_trumpet():
    return brass("C5", peaks((1700, 350, 1), (3300, 700, 0.9)), 0.1, 32, breath=0.02)


@sound(61, (0.03, 0.4, 0.9, 0.12))
def french_horn():
    return brass("C4", peaks((380, 330, 1), (900, 350, 0.25)), 0.75, late=0.012)


@sound(62, (0.012, 0.4, 0.88, 0.08))
def brass_section():
    return brass("C4", peaks((900, 800, 1), (2300, 1000, 0.6)), 0.5, late=0.004, cents=(-14, 0, 14))


@sound(63, (0.005, 0.6, 0.8, 0.09))
def synth_brass_1():
    return brass("C4", flat, 1.0, late=0.004, breath=0, cents=(-7, 7))


@sound(64, (0.04, 0.6, 0.85, 0.14))
def synth_brass_2():
    return brass("C4", peaks((0, 1500, 1)), 0.9, late=0.014, breath=0, cents=(-7, 7))


# ---- 木管 ----


def wind(root, spectrum, period=64, attack=0.015, breath=0.02, band=(1000, 5000), chiff=0.08):
    v = Voice(root, period, max(64, 4096 // period), 0.2)
    for k in range(1, 36):
        v.part(k, spectrum(k, k * v.frequency), rise=attack * (1 + 0.2 * k))
    v.noise(*band, breath, rise=0.01)
    v.noise(*band, chiff, 0.03, 0.004)
    return v.build()


def levels(*values):
    return lambda k, f: values[k - 1] if k <= len(values) else 0


SAX = {"vibrato": vibrato(5.2, 0.12, 0.3)}


@sound(65, (0.015, 0, 1, 0.07), **SAX)
def soprano_sax():
    return wind("C5", bright(0.45, peaks((1000, 500, 1), (2300, 600, 0.6))), 32, breath=0.03)


@sound(66, (0.015, 0, 1, 0.07), **SAX)
def alto_sax():
    return wind("C4", bright(0.4, peaks((650, 350, 1), (1600, 500, 0.7), (3000, 600, 0.3))), breath=0.03)


@sound(67, (0.02, 0, 1, 0.07), **SAX)
def tenor_sax():
    return wind("C4", bright(0.45, peaks((480, 300, 1), (1250, 450, 0.7), (2600, 600, 0.3))), breath=0.05)


@sound(68, (0.02, 0, 1, 0.07))
def baritone_sax():
    return wind("C3", bright(0.35, peaks((300, 220, 1), (850, 400, 0.8), (2000, 600, 0.3))), 96, breath=0.04)


@sound(69, (0.015, 0, 1, 0.06), vibrato=vibrato(5.4, 0.09, 0.3))
def oboe():
    return wind("C5", bright(0.1, peaks((1100, 350, 1), (2900, 600, 0.6))), 32, breath=0.012, chiff=0.04)


@sound(70, (0.02, 0, 1, 0.07), vibrato=vibrato(5.2, 0.09, 0.3))
def english_horn():
    return wind("C4", bright(0.1, peaks((850, 280, 1), (2100, 500, 0.4))), breath=0.012, chiff=0.03)


@sound(71, (0.015, 0, 1, 0.06))
def bassoon():
    return wind("C3", bright(0.2, peaks((450, 170, 1), (1150, 350, 0.35))), 96, breath=0.012, chiff=0.04)


@sound(72, (0.02, 0, 1, 0.07))
def clarinet():
    body = peaks((0, 1800, 1))
    # 奇数の倍音が強く、空洞のある音になる
    return wind("C4", lambda k, f: (1 if k % 2 else 0.06 + 0.02 * k) / k**0.85 * body(f), breath=0.012, chiff=0.03)


@sound(73, (0.015, 0, 1, 0.06), vibrato=vibrato(5.5, 0.1, 0.25))
def piccolo():
    return wind("C6", levels(1, 0.3, 0.12, 0.05), 16, 0.012, 0.05, (2000, 7000), 0.12)


@sound(74, (0.03, 0, 1, 0.09), vibrato=vibrato(5.2, 0.1, 0.3))
def flute():
    return wind("C5", levels(1, 0.45, 0.25, 0.07, 0.03), 32, 0.02, 0.06, (900, 5000), 0.15)


@sound(75, (0.02, 0, 1, 0.06))
def recorder():
    return wind("C5", levels(1, 0.08, 0.2, 0.03, 0.04), 32, 0.012, 0.025, (900, 5000), 0.1)


@sound(76, (0.01, 1.2, 0.75, 0.12))
def pan_flute():
    return wind("C5", levels(1, 0.06, 0.14), 32, 0.012, 0.12, (600, 4500), 0.5)


@sound(77, (0.02, 1.0, 0.7, 0.12))
def blown_bottle():
    return wind("C4", levels(1, 0.05, 0.04), 64, 0.03, 0.22, (250, 2500), 0.35)


@sound(78, (0.015, 1.5, 0.8, 0.12), vibrato=vibrato(4.6, 0.25, 0.3))
def shakuhachi():
    return wind("C5", levels(1, 0.35, 0.3, 0.08, 0.06), 32, 0.03, 0.15, (900, 6000), 0.6)


@sound(79, (0.03, 0, 1, 0.07), vibrato=vibrato(5.5, 0.2, 0.15))
def whistle():
    return wind("C6", levels(1, 0.03), 16, 0.02, 0.05, (1500, 6000), 0.05)


@sound(80, (0.025, 0, 1, 0.08), vibrato=vibrato(5, 0.08, 0.3))
def ocarina():
    return wind("C5", levels(1, 0.04, 0.07), 32, 0.02, 0.03, (600, 3500), 0.08)


# ---- 電子的な主旋律 ----


def lead(root, spectrum, cents=(0,), period=64, shape=None, chiff=0.0):
    alone = len(cents) == 1
    v = Voice(root, period, 1 if alone else 128, 0.1)
    for cent in cents:
        for k in range(1, 40):
            level = spectrum(k, k * v.frequency)
            v.part(k * 2 ** (cent / 1200), level, rise=0.002, phase=0 if alone else None)
    if chiff:
        v.noise(1500, 6000, chiff, 0.025)
    return v.build(shape)


def square(k, _):
    return (1 if k % 2 else 0) / k


def saw(k, _):
    return 1 / k


@sound(81, (0.003, 0, 1, 0.05))
def square_lead():
    return lead("C4", square)


@sound(82, (0.003, 0, 1, 0.05))
def saw_lead():
    return lead("C4", saw, (-7, 7))


@sound(83, (0.015, 0, 1, 0.07))
def calliope_lead():
    return wind("C5", levels(1, 0.35, 0.12, 0.1), 32, 0.01, 0.07, (1000, 6000), 0.2)


@sound(84, (0.002, 0, 1, 0.06))
def chiff_lead():
    return lead("C4", lambda k, f: square(k, f) * (0.8 if k < 8 else 0.3), chiff=0.5)


@sound(85, (0, 3, 0.7, 0.07))
def charang_lead():
    return plucked("C4", 64, 0.6, 0.75, 0.1, 0.5, noise=0.15, shape=drive(5), pair=27)


@sound(86, (0.03, 0, 1, 0.1), vibrato=vibrato(5.3, 0.15, 0.2))
def voice_lead():
    return ensemble("C4", peaks((650, 90, 1), (1080, 110, 0.8), (2900, 250, 0.5)), 0.2, (0,), 0.02, 0.03, 9)


@sound(87, (0.003, 0, 1, 0.06))
def fifth_lead():
    return lead("C4", saw, (-7, 7, 702))


@sound(88, (0.002, 1.2, 0.7, 0.06))
def bass_lead():
    return lead("C3", saw, (-7, 7), 96, drive(1.5))


# ---- 広がる持続音 ----


@sound(89, (0.005, 2.5, 0.6, 0.5))
def new_age_pad():
    v = Voice("C4", 64, 128, 0.35, 9)
    for cent in (-14, 0, 14):
        for k in range(1, 8):
            v.part(k * 2 ** (cent / 1200), 0.6 / k**2, rise=0.08)
    for ratio, level, tau in ((4, 0.7, 0.12), (7.02, 0.4, 0.08), (11, 0.2, 0.05)):
        v.part(ratio, level * 0.08, level, tau, 0.001)
    return v.build()


@sound(90, (0.15, 0, 1, 0.45))
def warm_pad():
    return ensemble("C4", peaks((0, 550, 1)), 0.8, (-14, 0, 14), 0.08)


@sound(91, (0.02, 1.5, 0.8, 0.25))
def polysynth_pad():
    return ensemble("C4", peaks((0, 2600, 1)), 0.8, (-14, 0, 14), 0.01, seed=11)


@sound(92, (0.18, 0, 1, 0.5))
def choir_pad():
    body = peaks((600, 130, 1), (1050, 160, 0.6), (2700, 300, 0.25))
    return ensemble("C4", body, 0.5, (-14, 0, 14, 27), 0.1, 0.05, 4)


def cloud(partials, rise, seed, detune=1.008, pre=0.35):
    """整数でない比の音を、少しずらした音と重ねる。"""
    v = Voice("C4", 64, 128, pre, seed)
    for ratio, level in partials:
        v.part(ratio, level, rise=rise)
        v.part(ratio * detune, level * 0.7, rise=rise)
    return v


@sound(93, (0.2, 0, 1, 0.5))
def bowed_pad():
    v = cloud([(1, 1), (2, 0.2), (2.76, 0.35), (5.4, 0.2)], 0.08, 5)
    v.noise(2000, 6000, 0.02)
    return v.build()


@sound(94, (0.1, 0, 1, 0.4))
def metallic_pad():
    partials = [(1, 1), (1.41, 0.35), (2, 0.4), (2.83, 0.4), (3.51, 0.35), (4.24, 0.25), (5.63, 0.25), (7.1, 0.2)]
    return cloud(partials, 0.05, 6).build()


@sound(95, (0.15, 0, 1, 0.5))
def halo_pad():
    body = peaks((450, 200, 1), (1900, 350, 0.45), (3600, 600, 0.35))
    return ensemble("C4", body, 0.5, (-14, 0, 14), 0.08, 0.03, 7)


@sound(96, (0.1, 0, 1, 0.4), tremolo=tremolo(0.8, 0.25))
def sweep_pad():
    v = Voice("C4", 64, 128, 0.9, 3)
    for cent in (-14, 0, 14):
        for k in range(1, 36):
            v.part(k * 2 ** (cent / 1200), 1 / k, rise=0.04 + 0.012 * k)
    return v.build()


# ---- 効果のある音 ----


@sound(97, (0, 2.0, 0, 0.6))
def rain():
    v = Voice("C5", 32, 256, 0.35, 97)
    for ratio, level, tau in ((1, 1, 1), (2.02, 0.4, 0.5), (3.9, 0.45, 0.15), (6.7, 0.3, 0.08), (1.01, 0.5, 1)):
        v.part(ratio, level * 0.4, level, tau, 0.001)
    v.noise(3000, 7000, 0.12, 0.08)
    return v.build()


@sound(98, (0.12, 0, 1, 0.5))
def soundtrack():
    return ensemble("C4", peaks((0, 1500, 1)), 0.8, (-7, 7, 695, 709), 0.12, seed=98)


@sound(99, (0, 1.8, 0, 0.5))
def crystal():
    partials = [(1, 1, 2), (2.99, 0.5, 0.5), (4.1, 0.35, 0.3), (6.8, 0.3, 0.15), (1.007, 0.5, 2)]
    return struck("C5", partials, 32, 256)


@sound(100, (0, 2.5, 0.45, 0.4))
def atmosphere():
    v = Voice("C4", 64, 128, 0.35, 10)
    for k in range(1, 30):
        level = abs(math.sin(math.pi * k * 0.17)) / k**0.7
        v.part(k, 0.25 ** (k / 3) / k, level, 0.1 / k**0.4, 0.0005)
    for k in range(1, 6):
        v.part(k * 2 ** (14 / 1200), 0.5 / k**1.6, rise=0.12)
    return v.build()


@sound(101, (0, 2.0, 0.6, 0.35))
def brightness():
    v = Voice("C4", 64, 128, 0.3, 11)
    for cent in (-7, 7):
        for k in range(1, 30):
            v.part(k * 2 ** (cent / 1200), 0.5 / k**0.9, 1 / k**0.6, 0.08, 0.001)
    v.part(8, 0.05, 0.6, 0.1, 0.001)
    return v.build()


@sound(102, (0.25, 0, 1, 0.6), vibrato=vibrato(3.2, 0.35, 0.1))
def goblins():
    v = cloud([(1, 1), (0.5, 0.8), (1.5, 0.3), (2.98, 0.3), (4.49, 0.25), (6.2, 0.15)], 0.12, 12, 1.012, 0.7)
    v.noise(700, 2500, 0.08)
    return v.build()


@sound(103, (0, 0, 1, 0.5))
def echoes():
    rate, count = 16744, 16384
    times = np.arange(count) / rate
    output = np.zeros(count)
    # 残響を、素材の中の繰り返しで表す
    for number in range(5):
        since = np.maximum(0, times - number * 0.17)
        for k, level in ((1, 1), (2, 0.4), (3, 0.3), (5, 0.12)):
            part = np.sin(2 * np.pi * 261.63 * k * since) * np.exp(-since / (0.12 / k**0.4))
            output += part * level * 0.6**number
    return Wave(output * np.minimum(1, (times[-1] - times) / 0.05), rate, 261.63)


@sound(104, (0.01, 0, 1, 0.3), vibrato=vibrato(6.5, 0.2, 0.05))
def sci_fi():
    return cloud([(1, 1), (2.01, 0.5), (3.02, 0.4), (4.51, 0.4), (6.98, 0.3)], 0.004, 14).build()


# ---- 民族楽器 ----


@sound(105, (0, 2.0, 0, 0.2))
def sitar():
    v = Voice("C4", 64, 64, 0.35, 15)
    # 駒に触れる弦のうなりとして、高い倍音を強く残す
    for k in range(1, 40):
        level = (0.4 + math.exp(-(((k - 9) / 6) ** 2))) / k**0.5
        v.part(k, level * 0.4, level, 0.15, 0.001 + 0.004 * k)
        v.part(k * 1.016, level * 0.15, level * 0.4, 0.2, 0.001)
    v.noise(2000, 6000, 0.1, 0.01)
    return v.build()


@sound(106, (0, 0.8, 0, 0.06))
def banjo():
    return plucked("C4", 64, 0.45, 0.45, 0.09, 0.12, peaks((500, 300, 1), (1100, 500, 0.9), (3000, 900, 0.5)), 0.15)


@sound(107, (0, 0.75, 0, 0.06))
def shamisen():
    body = peaks((420, 200, 0.8), (900, 350, 1), (2700, 800, 0.7))
    return plucked("C4", 64, 0.35, 0.5, 0.07, 0.14, body, 0.3, band=(300, 3500))


@sound(108, (0, 1.7, 0, 0.25))
def koto():
    return plucked("C4", 64, 0.7, 0.4, 0.06, 0.3, peaks((350, 300, 1), (1300, 700, 0.6)), 0.07)


@sound(109, (0, 0.9, 0, 0.18))
def kalimba():
    return struck("C4", [(1, 1, 1), (5.4, 0.3, 0.06), (2, 0.08, 0.3), (9.1, 0.12, 0.03)], noise=0.08, band=(400, 3000))


@sound(110, (0.01, 0, 1, 0.04))
def bagpipe():
    body = peaks((950, 450, 1), (2100, 500, 0.9), (3500, 700, 0.6))
    return reed("C4", bright(0.05, body), periods=1)


@sound(111, (0.015, 0, 1, 0.08), vibrato=vibrato(6.2, 0.16, 0.12))
def fiddle():
    return bowed("A4", peaks((450, 150, 0.8), (1200, 350, 1), (3000, 900, 1.1)), 0.5, 40, 0.012, 0.025, 2)


@sound(112, (0.012, 0, 1, 0.05), vibrato=vibrato(6, 0.22, 0.15))
def shanai():
    return wind("C5", bright(-0.1, peaks((1300, 350, 1), (3100, 600, 0.8))), 32, breath=0.02, chiff=0.05)


# ---- 音階のある打楽器 ----


@sound(113, (0, 1.4, 0, 0.4))
def tinkle_bell():
    return struck("C6", [(1, 0.8, 1.5), (2.4, 0.8, 0.8), (3.9, 0.5, 0.4), (5.2, 0.3, 0.2)], 16, 512, noise=0.05)


@sound(114, (0, 0.6, 0, 0.12))
def agogo():
    partials = [(1, 1, 0.5), (1.47, 0.6, 0.3), (2.57, 0.5, 0.15), (4.1, 0.35, 0.06), (5.7, 0.2, 0.04)]
    return struck("A4", partials, 40, 128, noise=0.08)


@sound(115, (0, 1.2, 0, 0.2))
def steel_drum():
    partials = [(1, 0.8, 1), (2, 1, 0.5), (3, 0.35, 0.25), (4.02, 0.3, 0.15), (5.5, 0.15, 0.07), (1.016, 0.4, 1)]
    return struck("C4", partials, noise=0.06)
