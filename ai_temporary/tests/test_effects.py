"""第 2 版の効果（エコー、リバーブ、コーラス）と、ループの継ぎ目を確かめる。"""

import numpy as np
import pytest
from helpers import raw_song
from test_expression import BENT, NOTES, PAN, PLACES, VIBRATO, check_loop, everything
from test_midi import controls, load
from test_phrase import PATTERNS
from test_synthesis import ALL, RATE, decibels, difference, make, mix, record, track

from retro_music_master.issues import ContentError
from retro_music_master.output.midi import create_midi
from retro_music_master.song.document import song_end, validate
from retro_music_master.song.operations import apply_operations
from retro_music_master.synthesis.analysis import analyze_song
from retro_music_master.synthesis.effects import Chorus, reverb_response
from retro_music_master.synthesis.mixer import Mixer
from retro_music_master.synthesis.synthesizer import Synthesizer

SENDS = {"echo": {"echo": 0.8}, "reverb": {"reverb": 0.8}, "chorus": {"chorus": 0.9}}
ALL_SENDS = {"echo": 0.6, "reverb": 0.5, "chorus": 0.7}
SETTINGS = {
    "echo_settings": {"time": 333, "feedback": 0.8, "repeats": 5},
    "reverb_settings": {"time": 1.1, "brightness": 0.3},
    "chorus_settings": {"rate": 0.73, "depth": 10},
}


def wet(song, count, rate=RATE, start=0):
    """効果だけの音を返す。"""
    dry = {**song, "tracks": [{**item, "echo": 0, "reverb": 0, "chorus": 0} for item in song["tracks"]]}
    return mix(song, count, start, rate=rate) - mix(dry, count, start, rate=rate)


def test_echo_repeats_the_dry_sound():
    song = make([track("lead", (0, 240, 60), echo=0.5, pan=-0.4)], echo_settings={"time": 480, "repeats": 3})
    plain = mix(make([track("lead", (0, 240, 60), pan=-0.4)]), 3 * RATE)
    expected = np.zeros_like(plain)
    for number in (1, 2, 3):
        shift = number * RATE // 2
        expected[shift:] += plain[:-shift] * 0.25 * 0.6 ** (2 * (number - 1))
    assert np.allclose(wet(song, 3 * RATE), expected, atol=1e-6)


def test_echo_interval_uses_the_first_tempo():
    tempos = [{"start": 0, "bpm": 60}, {"start": 120, "bpm": 240}]
    song = make([track("lead", (0, 120, 60), echo=1)], tempos=tempos, echo_settings={"time": 480, "repeats": 1})
    sound = np.abs(wet(song, 2 * RATE)).max(axis=1)
    assert np.flatnonzero(sound > 1e-4)[0] == pytest.approx(RATE, abs=100)


def test_reverb_is_a_convolution():
    song = make([track("bell", (0, 240, 60), reverb=0.7, pan=0.3)], reverb_settings={"time": 0.9})
    plain = mix(make([track("bell", (0, 240, 60), pan=0.3)]), 2 * RATE)
    response = reverb_response(0.9, 0.5, RATE)
    size = 2**18
    product = np.fft.rfft(plain.T, size) * np.fft.rfft(response, size)
    expected = np.fft.irfft(product, size)[:, : 2 * RATE].T * 0.49
    assert np.allclose(wet(song, 2 * RATE), expected, atol=1e-6)


@pytest.mark.parametrize("rate", [22050, 44100, 48000])
def test_reverb_response(rate):
    for seconds in (0.1, 1.5, 5):
        bright, dark = (reverb_response(seconds, value, rate) for value in (1, 0))
        for response in (bright, dark):
            assert response.shape == (2, round(seconds * rate))
            assert np.allclose(np.sum(response**2, axis=1), 1)
            assert np.abs(response[:, -1]).max() < 1e-4
            assert abs(np.corrcoef(response)[0, 1]) < 0.2
        half = bright.shape[1] // 2
        tenth = bright.shape[1] // 10
        levels = [np.sqrt(np.mean(bright[:, at : at + tenth] ** 2)) for at in (0, half)]
        assert decibels(levels[1] / levels[0]) == pytest.approx(-30, abs=3)

    def brightness(samples):
        power = np.abs(np.fft.rfft(samples[:, samples.shape[1] // 4 :])) ** 2
        return power[:, power.shape[1] // 3 :].sum() / power.sum()

    assert brightness(dark) < brightness(reverb_response(5, 0.5, rate)) < brightness(bright)


def test_chorus_sways_in_opposite_directions():
    settings = {"rate": 1, "depth": 5}
    song = make([track("lead", (0, 1920, 60), chorus=1)], chorus_settings=settings)
    plain = mix(make([track("lead", (0, 1920, 60))]), 2 * RATE)
    result = wet(song, 2 * RATE)
    times = np.arange(2 * RATE)
    for channel, sign in ((0, 1), (1, -1)):
        delays = RATE * (0.015 + sign * 0.005 * np.sin(2 * np.pi * times / RATE))
        expected = np.interp(times - delays, times, plain[:, channel], left=0)
        assert np.allclose(result[2000:, channel], expected[2000:], atol=1e-6)


@pytest.mark.parametrize("name", SENDS)
@pytest.mark.parametrize("rate", [22050, 44100, 48000])
def test_effects_loop(name, rate):
    for place in PLACES.values():
        check_loop(make([track("bell", *NOTES, **SENDS[name])], **SETTINGS, **place), rate)


@pytest.mark.parametrize("place", PLACES)
def test_long_responses_loop(place):
    """ループより長い響きと、ループより遅い揺れを確かめる。"""
    settings = {
        "echo_settings": {"time": 600, "feedback": 0.95, "repeats": 16},
        "reverb_settings": {"time": 5, "brightness": 1},
        "chorus_settings": {"rate": 0.1, "depth": 10},
    }
    check_loop(make([track("lead", *NOTES, **ALL_SENDS)], volume=0.3, **settings, **PLACES[place]))


def test_sound_that_ended_before_the_loop_start():
    """開始点の前に鳴り終わり、響きだけが開始点の後に残る音を確かめる。"""
    for name in ("echo", "reverb"):
        song = make([track("lead", (0, 240, 60), (1440, 240, 67), **SENDS[name])], **SETTINGS, loop_start=480, length=7680)
        check_loop(song)
        result = analyze_song(song, ALL, 0, song_end(song))[0]["loop"]
        assert (result["cause"], result["effect"]) == ("crossing", name)


@pytest.mark.parametrize("rate", [22050, 48000])
@pytest.mark.parametrize("place", PLACES)
def test_everything_with_effects_loops(place, rate):
    raw = everything(**PLACES[place], **SETTINGS)
    for number, item in enumerate(raw["tracks"]):
        item.update({name: (0.2, 0.5, 0)[(number + n) % 3] for n, name in enumerate(SENDS)})
    phrase = track("lead", *(values[:3] for values in PATTERNS["both"]), mode="mono", **ALL_SENDS, **PAN, **VIBRATO, **BENT)
    phrase["id"] = "phrase"
    extra = make([phrase], **PLACES[place])["tracks"][0]
    for number, values in enumerate(extra["notes"]):
        values |= {"id": f"n{1000 + number}", "glide": 120, "legato": True}
    raw["tracks"].append(extra)
    raw["next_note"] = 2000
    check_loop(validate(raw), rate)


def test_chorus_settings_are_kept():
    song = make([track("lead", *NOTES, chorus=1)], loop_start=0, chorus_settings={"rate": 0.77})
    assert song["chorus_settings"] == {"rate": 0.77, "depth": 3}


def test_any_position_and_track_matches():
    song = everything(loop_start=960, **SETTINGS)
    for number, item in enumerate(song["tracks"]):
        item.update(ALL_SENDS if number % 2 else {"reverb": 0.4})
    whole = mix(song, 300_000)
    mixer = Mixer(song, ALL, Synthesizer(RATE))
    # 前後に動いても、曲頭から続けて読んだ音と同じになる
    for start, count in ((150_000, 777), (150_777, 20_000), (40_000, 5000), (290_000, 10_000), (0, 100), (8000, 400)):
        assert np.allclose(mixer.render(start, count), whole[start : start + count], atol=1e-6)
    recording, samples = record(song)
    total = 0
    for item in song["tracks"]:
        part, alone = record(song, tracks=[item["id"]])
        assert part.loop == recording.loop
        total = total + alone
    assert np.allclose(total, samples, atol=1e-5)


def test_stream_can_be_canceled():
    song = everything(**SETTINGS)
    for item in song["tracks"]:
        item.update(ALL_SENDS)
    stream = Mixer(song, ALL, Synthesizer(RATE)).stream()
    answers = iter([False] * 3 + [True])
    assert stream.read(50_000, 1000, lambda: next(answers)) is None
    assert np.allclose(stream.read(50_000, 1000).T, mix(song, 51_000)[50_000:], atol=1e-6)


def test_song_without_loop_ends_after_the_response():
    for name, seconds in (("echo", 0.9), ("reverb", 1.5), ("chorus", 0.025)):
        song = make([track("lead", (0, 1920, 60), **SENDS[name])], echo_settings={"time": 288, "repeats": 3})
        plain = record(make([track("lead", (0, 1920, 60))]))[0]
        recording, samples = record(song)
        assert recording.duration - plain.duration == pytest.approx(seconds, abs=0.001)
        assert np.abs(samples[plain.length : plain.length + 500]).max() > 1e-4


def test_extension_shows_the_effect():
    song = make([track("lead", (0, 1920, 60), echo=0.5, chorus=0.5)], loop_start=0, length=1920)
    result = analyze_song(song, ALL, 0, 1920)[0]["loop"]
    assert (result["cause"], result["track"], result["effect"]) == ("tail", "t_lead", "echo")
    assert result["extension"] == pytest.approx(record(song)[0].loop.start / RATE, abs=0.001)
    silent = make([track("lead", (0, 1920, 60)), track("bell", reverb=1)], loop_start=0)
    assert analyze_song(silent, ALL, 0, 1920)[0]["loop"]["effect"] is None


def test_settings():
    song = validate(raw_song())
    assert song["echo_settings"] == {"time": 360, "feedback": 0.6, "repeats": 4}
    result = apply_operations(song, [
        {"op": "set", "path": "echo_settings.time", "value": 240},
        {"op": "set", "path": "reverb_settings", "value": {"time": 3}},
        {"op": "set", "path": "drums.reverb", "value": 0.4},
        {"op": "set", "path": "chorus_settings.depth", "value": 9},
        {"op": "unset", "path": "chorus_settings"},
    ])  # fmt: skip
    assert result.song["echo_settings"]["time"] == 240
    assert result.song["reverb_settings"] == {"time": 3, "brightness": 0.5}
    assert result.song["chorus_settings"] == {"rate": 0.8, "depth": 3}
    assert result.song["tracks"][1]["reverb"] == 0.4
    # 元の曲は変わらない
    assert song["echo_settings"]["time"] == 360 and song["tracks"][1]["reverb"] == 0
    for path, value, code, where in (
        ("echo_settings.repeats", 17, "out_of_range", "echo_settings.repeats"),
        ("echo_settings.time", 3840, "out_of_range", "echo_settings"),
        ("echo_settings.tim", 1, "unknown_field", "echo_settings.tim"),
        ("melody.echo", 1.1, "out_of_range", "melody.echo"),
        ("reverb_settings", 3, "invalid_type", "reverb_settings"),
    ):
        with pytest.raises(ContentError) as caught:
            apply_operations(song, [{"op": "set", "path": path, "value": value}])
        issue = caught.value.issues[0]
        assert (issue.code, issue.details["path"], issue.details["operation"]) == (code, where, 1)


def test_midi():
    raw = make([track("lead", *NOTES, reverb=0.5, chorus=1, echo=0.3)], loop_start=960)
    items = load(raw)[1]
    assert controls(items, 91) == [(0, 64), (960, 64)]
    assert controls(items, 93) == [(0, 127), (960, 127)]
    issue = next(i for i in create_midi(raw, ALL).warnings if i.code == "expression_approximated")
    assert issue.details["value"] == ["echo", "reverb", "chorus"]
    assert not controls(load(make([track("lead", *NOTES)]))[1], 91)


def test_chorus_is_smooth_at_the_seam():
    """ループの長さが揺れの周期に合わなくても、継ぎ目で揺れが飛ばないことを確かめる。"""
    for length in (1000, 3840, 5001):
        song = make([track("lead", (0, 240, 60), chorus=1)], loop_start=480, length=480 + length, **SETTINGS)
        timeline = Mixer(song, ALL, Synthesizer(RATE)).timeline
        # 途切れのない低い音を送り、出力の段差だけを見る
        chorus = Chorus(song, timeline)
        output = chorus.read(lambda a, b: np.sin(np.arange(a, b) * 0.02) * np.ones((2, 1)), 0, timeline.end + 2000)
        bends = np.abs(np.diff(output, n=2, axis=1))
        assert bends[:, timeline.end - 5 : timeline.end + 5].max() < 2 * bends[:, timeline.loop_start + 5 : timeline.end - 5].max()
