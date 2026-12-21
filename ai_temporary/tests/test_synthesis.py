"""合成、ミックス、ループの音を、数値の基準で確かめる。基準は documents/10-Quality.md に示す。"""

import copy
import math

import numpy as np
import pytest
import retro_synth
from helpers import TONES, note, raw_song

from retro_music_master.output.audio import Preview, Recording, to_pcm16
from retro_music_master.song.document import validate
from retro_music_master.song.folder import import_tone
from retro_music_master.song.timing import Tempos
from retro_music_master.synthesis.mixer import Mixer
from retro_music_master.synthesis.synthesizer import Synthesizer

RATE = 44100
PITCHED = ["lead", "chime", "crystal", "bass", "bell", "wave", "organ", "pluck"]
ALL = {name: import_tone(name, TONES / f"{name}.rtone.json") for name in [*PITCHED, "noise", "sample"]}


def make(tracks, **items):
    entries = [tone.entry for tone in ALL.values()]
    number = 0
    for track in tracks:
        notes = []
        for values in track.get("notes", ()):
            number += 1
            notes.append(note(number, *values))
        track["notes"] = notes
    items = {"volume": 1, "next_note": number + 1, **items}
    return validate(raw_song(tones=entries, tracks=tracks, **items))


def track(tone, *notes, **items):
    return {"id": f"t_{tone}", "tone": tone, "notes": list(notes), **items}


def mix(song, count, start=0, passes=None, rate=RATE):
    return Mixer(song, ALL, Synthesizer(rate), passes).render(start, count)


def record(song, **options):
    recording = Recording(song, ALL, **options)
    return recording, np.concatenate(list(recording.blocks()))


def difference(first, second):
    """16ビットの値での差の最大を返す。"""
    return np.abs(to_pcm16(first).astype(int) - to_pcm16(second)).max()


def decibels(ratio):
    return 20 * math.log10(ratio)


def fundamental(samples, expected, rate=RATE):
    """expected の近くにある成分の周波数を、位相の進みから精密に求める。"""
    size = len(samples) // 2
    window = np.hanning(size)
    times = np.arange(size) / rate
    # 窓の分解能より少し広い範囲から、最も強い周波数を選ぶ
    width = 3 * rate / size
    candidates = np.linspace(expected - width, expected + width, 61)
    powers = [abs(np.sum(samples[:size] * window * np.exp(-2j * np.pi * f * times))) for f in candidates]
    frequency = candidates[int(np.argmax(powers))]
    wave = np.exp(-2j * np.pi * frequency * times) * window
    hop = round(rate / frequency)
    first, second = (np.sum(samples[o : o + size] * wave) for o in (0, hop))
    advance = np.angle(second / first * np.exp(-2j * np.pi * frequency * hop / rate))
    return frequency + advance * rate / (2 * np.pi * hop)


def steady(tone):
    """音高だけを測れるよう、音色の時間変化と、意図して付けた音程のずれを除く。

    FM は音色が変わる途中で基音の向きが反転し、周波数が揺れたように見えるためである。
    """
    settings = copy.deepcopy(tone.document["tone"])
    settings["vibrato"]["depth"] = 0
    for operator in settings.get("operators", ()):
        envelope = operator["envelope"]
        if "times" in envelope:
            envelope.update(times=[0, 0, 0, 0], levels=[1, 1, 1, 0])
        else:
            envelope.update(attack=0, decay=0, sustain=1)
            if "sustain_decay" in envelope:
                envelope["sustain_decay"] = None
        if operator.pop("frequency", None):
            operator["ratio"] = 1
        operator["detune"] = 0
    return type(tone)(tone.entry, tone.content, {**tone.document, "tone": settings})


@pytest.mark.parametrize("name", PITCHED)
def test_all_keys_are_in_tune(name):
    """全96鍵の音高のずれを、100分の3半音以内とする。"""
    tones = {name: steady(ALL[name])}
    for pitch in range(24, 120):
        expected = 440 * 2 ** ((pitch - 69) / 12)
        # PCM は、素材が終わるまでの短い間で測る
        seconds = min(0.4, 0.2 * 2 ** ((57 - pitch) / 12)) if name == "pluck" else 0.4
        song = make([track(name, (0, math.ceil(seconds * 960), pitch))])
        samples = Mixer(song, tones, Synthesizer(RATE)).render(0, round(seconds * RATE))[:, 0]
        assert np.abs(samples).max() > 0.01
        cents = 1200 * math.log2(fundamental(samples, expected) / expected)
        assert abs(cents) <= 3, (pitch, cents)


def test_unpitched_tone_ignores_keys():
    low, high = (mix(make([track("noise", (0, 480, pitch))]), RATE // 2) for pitch in (24, 119))
    assert np.array_equal(low, high) and np.abs(low).max() > 0


def test_notes_start_and_end_at_calculated_samples():
    tempos = [{"start": 0, "bpm": 120}, {"start": 960, "bpm": 61.7}, {"start": 5000, "bpm": 200}]
    notes = [(start, 120, 60) for start in range(0, 560_000, 5_003)]
    song = make([track("organ", *notes)], tempos=tempos)
    mixer = Mixer(song, ALL, Synthesizer(RATE))
    line = mixer.timeline.lines[0]
    table = Tempos(tempos)
    for index, (start, length, _) in enumerate(notes):
        assert abs(line.starts[index] - table.seconds(start) * RATE) <= 1
        released = line.starts[index] + line.lengths[index]
        assert abs(released - table.seconds(start + length) * RATE) <= 1
    # 曲の終わり近くでも、計算した位置から音が出る
    last = int(line.starts[-1])
    samples = mixer.render(last - 100, 400)[:, 0]
    assert not samples[:100].any()
    assert samples[100:105].any()


def test_velocity_and_volumes_follow_square_law():
    def peak(velocity=127, volume=1.0, **items):
        song = make([track("lead", (0, 480, 60, velocity), **items)], volume=volume)
        return np.abs(mix(song, RATE // 2)).max()

    base = peak()
    assert abs(decibels(peak(velocity=64) / base) - decibels((64 / 127) ** 2)) < 0.1
    for items in ({"volume": 0.5}, {"volume_curve": [[0, 0.5]]}):
        assert abs(decibels(peak(**items) / base) - decibels(0.25)) < 0.1
    drum = {"id": "d", "type": "drum", "notes": [(0, 480, 36, 127)]}
    drum["keys"] = [{"key": 36, "tone": "lead", "pitch": 60, "volume": 0.5}]
    assert abs(decibels(np.abs(mix(make([drum]), RATE // 2)).max() / base) - decibels(0.25)) < 0.1


def test_pan():
    def levels(pan):
        left, right = np.abs(mix(make([track("lead", (0, 480, 60), pan=pan)]), RATE // 2)).max(0)
        return left, right

    center = levels(0)
    assert abs(decibels(center[0] / center[1])) < 0.1
    left, right = levels(-1)
    assert right < 1e-9 and abs(decibels(left / center[0]) - decibels(math.sqrt(2))) < 0.1
    left, right = levels(1)
    assert left < 1e-9


def test_volume_curve_points_and_tail():
    # 120 BPM。1拍ごとに、階段、直線、最後の値の維持を確かめる
    curve = [[480, 0.5, "step"], [960, 1, "linear"], [1440, 0]]
    held = mix(make([track("organ", (0, 1920, 60))]), RATE)
    shaped = mix(make([track("organ", (0, 1920, 60), volume_curve=curve)]), RATE)
    beat = RATE // 2
    assert np.allclose(shaped[: 2 * beat], held[: 2 * beat] * 0.25)
    later = mix(make([track("organ", (0, 1920, 60), volume_curve=curve)]), beat, 2 * beat)
    reference = mix(make([track("organ", (0, 1920, 60))]), beat, 2 * beat)
    slope = (1 - np.arange(beat) / beat)[:, None] ** 2
    assert np.allclose(later, reference * slope, atol=1e-6)
    assert not mix(make([track("organ", (0, 1920, 60), volume_curve=curve)]), 100, 3 * beat).any()


def test_linear_curve_follows_ticks_across_tempo_changes():
    curve = [[0, 0], [1920, 1]]
    tempos = [{"start": 0, "bpm": 120}, {"start": 960, "bpm": 60}]
    song = make([track("organ", (0, 1920, 60), volume_curve=curve)], tempos=tempos)
    line = Mixer(song, ALL, Synthesizer(RATE)).timeline.lines[0]
    seconds = {0.5: 0.25, 1: 0.5, 2: 0.75, 3: 1}
    for second, value in seconds.items():
        assert line.volume_curve.at(np.array([round(second * RATE)]))[0] == pytest.approx(value)


def test_pitch_curve():
    plain = mix(make([track("lead", (0, 960, 72))]), RATE)
    bent = mix(make([track("lead", (0, 960, 60), pitch_curve=[[0, 12]])]), RATE)
    assert difference(plain, bent) <= 1
    # 途中で変わる音程は、余韻と和音にも掛かる
    curve = [[0, 0, "step"], [480, 2]]
    song = make([track("organ", (0, 960, 60), (0, 960, 67), pitch_curve=curve)])
    half = RATE // 2
    samples = mix(song, half, half + 1000)[:, 0]
    for pitch in (62, 69):
        expected = 440 * 2 ** ((pitch - 69) / 12)
        assert abs(1200 * math.log2(fundamental(samples, expected) / expected)) < 3
    noise = [track("noise", (0, 960, 60)), track("noise", (0, 960, 60), pitch_curve=curve)]
    assert np.array_equal(*(mix(make([item]), RATE) for item in noise))


def test_low_pitch_is_limited_with_warning():
    song = make([track("lead", (0, 480, 24), pitch_curve=[[0, -12]])])
    recording, samples = record(song)
    assert [issue.code for issue in recording.warnings()] == ["pitch_limited"]
    expected = retro_synth.render(ALL["lead"].document["tone"], 20.0, 1.0, RATE // 2, RATE)
    level = (100 / 127) ** 2 * math.cos(math.pi / 4)
    assert np.allclose(samples[: len(expected), 0], expected * level, atol=1e-6)


def test_mono_stops_previous_tail():
    notes = ((0, 480, 60), (480, 480, 67))
    tone = retro_synth.render(ALL["bell"].document["tone"], 440.0, 1.0, RATE // 2, RATE)
    assert np.abs(tone[RATE // 2 + 200 :]).max() > 0.01
    poly, mono = (mix(make([track("bell", *notes, mode=mode)]), RATE) for mode in ("poly", "mono"))
    second = mix(make([track("bell", notes[1])]), RATE)
    start, fade = RATE // 2, round(0.002 * RATE)
    assert np.array_equal(poly[:start], mono[:start])
    assert np.array_equal(mono[start + fade :], second[start + fade :])
    assert difference(poly[start + fade :], second[start + fade :]) > 10
    # 最後の音は余韻まで鳴る
    recording, _ = record(make([track("bell", *notes, mode="mono")], length=960))
    tail = retro_synth.release_time(ALL["bell"].document["tone"])
    assert recording.length == RATE + round(tail * RATE)


def test_blocks_do_not_affect_samples():
    song = busy_song(loop_start=960)
    whole = mix(song, 200_000)
    parts = [mix(song, 777, start) for start in range(100_000, 103_108, 777)]
    assert np.array_equal(np.concatenate(parts), whole[100_000 : 100_000 + 777 * len(parts)])


def test_reused_waves_match_fresh_ones():
    song = busy_song()
    reused = mix(song, 200_000)

    class Fresh(Synthesizer):
        def wave(self, *arguments):
            return Synthesizer(self.sample_rate).wave(*arguments)

    assert difference(Mixer(song, ALL, Fresh(RATE)).render(0, 200_000), reused) <= 1


def busy_song(**items):
    """和音、単音、ドラム、曲線、途中のテンポ変更を含む短い曲を返す。"""
    drum = {"id": "drums", "type": "drum", "pan": 0.3, "notes": [(n * 240, 60, 36 + n % 2) for n in range(16)]}
    drum["keys"] = [{"key": 36, "tone": "bass", "pitch": 36}, {"key": 37, "tone": "noise"}]
    tracks = [
        track("bell", (0, 480, 60), (0, 960, 64), (1440, 2400, 67), pan=-0.5),
        track("lead", *((n * 480, 480, 72 + n) for n in range(8)), mode="mono",
              pitch_curve=[[0, 0], [2000, 1], [3840, -1]], volume_curve=[[0, 1], [3840, 0.2]]),
        drum,
    ]  # fmt: skip
    tempos = [{"start": 0, "bpm": 131}, {"start": 1920, "bpm": 90}]
    return make(tracks, **{"volume": 0.4, "tempos": tempos, **items})


def looped(recording, samples, count):
    """ファイルのループ情報に従って、count 標本まで再生した音を返す。"""
    start, length = recording.loop.start, recording.loop.length
    positions = np.arange(count)
    return samples[np.where(positions < start, positions, start + (positions - start) % length)]


LOOPS = {
    "basic": busy_song(loop_start=0),
    "intro": busy_song(loop_start=960),
    # 開始点をまたいで長く伸びる音
    "crossing": make([track("bell", (0, 2880, 60), (3360, 480, 64))], loop_start=480),
    # ループより長い余韻
    "long_tail": make([track("bell", (0, 480, 60), (500, 60, 64))], loop_start=480, length=600),
    "mono_tail": make([track("bell", (0, 60, 60), (900, 60, 64), mode="mono")], loop_start=0, length=960),
    "off_beat": make([track("bell", (0, 480, 60), (481, 700, 64))], loop_start=333, length=1777),
    "silent": make([track("bell")], loop_start=480),
}


@pytest.mark.parametrize("name", LOOPS)
def test_loop_matches_continuous_synthesis(name):
    song = LOOPS[name]
    recording, samples = record(song)
    count = recording.length + 3 * recording.loop.length
    assert difference(looped(recording, samples, count), mix(song, count)) <= 1
    # 余白の分も、ループの続きと一致する
    assert len(samples) >= recording.loop.start + recording.loop.length + round(0.1 * RATE)


def test_documented_loop_positions():
    # S は2秒、E は34秒、余韻は0.5秒
    tone = copy.deepcopy(ALL["lead"].document)
    tone["tone"]["envelope"]["release"] = 0.5
    tones = {"lead": type(ALL["lead"])(ALL["lead"].entry, b"", tone)}
    song = make([track("lead", (960 * 33, 960, 60))], loop_start=1920, length=960 * 34)
    recording = Recording(song, tones)
    assert (recording.loop.start, recording.loop.length) == (110250, 1411200)
    assert recording.duration == pytest.approx(34.6)
    # 開始点をまたいで伸びる音の分も、ループの位置をずらす
    song = make([track("lead", (0, 960 * 12, 60))], loop_start=1920, length=960 * 34)
    assert Recording(song, tones).loop.start == round((2 + 10.5) * RATE)


def test_note_before_loop_is_not_repeated():
    song = make([track("bell", (0, 100, 60))], loop_start=960, length=1920)
    samples = mix(song, 10 * RATE)
    assert samples[:RATE].any() and not samples[2 * RATE :].any()


def test_preview():
    song = LOOPS["intro"]
    timeline = Mixer(song, ALL, Synthesizer(RATE)).timeline
    fade_start = timeline.loop_start + 2 * timeline.loop_length
    recording, samples = record(song, preview=Preview(2, 3))
    assert recording.loop is None
    assert len(samples) == fade_start + 3 * RATE
    plain = mix(song, len(samples))
    assert np.array_equal(samples[:fade_start], plain[:fade_start])
    middle = fade_start + 3 * RATE // 2
    assert np.allclose(samples[middle], plain[middle] * 0.25)
    # フェードなしでは、次の周に入らず余韻まで鳴らす
    recording, samples = record(song, preview=Preview(2, 0))
    assert len(samples) > fade_start
    # 音程が変わる音は、終わる直前の数標本だけ、続きの違いを反映する
    assert difference(samples[:fade_start], plain[:fade_start]) <= 1
    once = make([track("bell", (0, 480, 60), (480, 480, 64))])
    loop = make([track("bell", (0, 480, 60), (480, 480, 64))], loop_start=0)
    assert np.array_equal(record(loop, preview=Preview(1, 0))[1], record(once)[1])


def test_single_play_keeps_rests_and_tail():
    recording, samples = record(make([track("bell", (0, 480, 60))], length=1920 * 2))
    assert len(samples) == 4 * RATE
    recording, samples = record(make([track("bell", (1440, 480, 60))]))
    tail = retro_synth.release_time(ALL["bell"].document["tone"])
    assert len(samples) == 2 * RATE + round(tail * RATE)
    assert recording.loop is None


def test_tracks_add_up_to_the_whole():
    song = busy_song(loop_start=960)
    recording, whole = record(song)
    parts = []
    for item in song["tracks"]:
        part, samples = record(song, tracks=[item["id"]])
        assert (part.length, part.loop) == (recording.length, recording.loop)
        parts.append(samples)
    assert np.allclose(sum(parts), whole)


def test_safe_volume_removes_clipping():
    def tracks():
        return [{**track("lead", (0, 960, 60, 127)), "id": f"t{n}"} for n in range(4)]

    recording, _ = record(make(tracks(), volume=0.9))
    assert recording.clipping
    assert recording.warnings()[0].code == "clipping"
    fixed, _ = record(make(tracks(), volume=recording.safe_volume))
    assert not fixed.clipping and fixed.safe_volume is None
    assert fixed.peak > 0.9
