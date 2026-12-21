"""第 2 版の表現（音色、定位、ビブラートの曲線）と、ループの継ぎ目を確かめる。"""

import json
import math

import numpy as np
import pytest
import retro_synth
from helpers import TONES, raw_song
from test_midi import controls, load
from test_synthesis import ALL, RATE, busy_song, difference, looped, make, mix, record, track

from retro_music_master.issues import ContentError
from retro_music_master.output.midi import create_midi
from retro_music_master.song.document import song_end, validate
from retro_music_master.song.expression import expression_warnings, timbre_values
from retro_music_master.song.operations import apply_operations
from retro_music_master.synthesis.analysis import analyze_song

LEVEL = (100 / 127) ** 2 * math.cos(math.pi / 4)

# 音源ごとの、使える音色の曲線。曲末と開始点で値を大きく変える
TIMBRES = {
    "lead": {"duty_curve": [[0, 10], [3840, 50]]},
    "noise": {"noise_rate_curve": [[0, 500], [3840, 20000]]},
    "chime": {"modulation_curve": [[0, 0], [3840, 2]]},
    "crystal": {"feedback_curve": [[0, 0], [3840, 1]]},
    "bass": {"modulation_curve": [[0, 0], [3840, 2]], "feedback_curve": [[0, 1], [3840, 0]]},
    "bell": {"modulation_curve": [[0, 2], [3840, 0]]},
    "organ": {"brightness_curve": [[0, 0], [3840, 2]]},
}
PAN = {"pan": 0.2, "pan_curve": [[0, -1], [3840, 1]]}
VIBRATO = {"vibrato_curve": [[0, 0], [3840, 2]], "vibrato_rate": 5.7, "vibrato_delay": 0.05}
BENT = {"pitch_curve": [[0, -3], [3840, 5]], "volume_curve": [[0, 0.2], [3840, 1]]}
NOTES = ((0, 700, 60), (720, 900, 67), (1700, 1000, 64), (2880, 960, 72))
PLACES = {
    "start": {"loop_start": 0},
    "intro": {"loop_start": 960},
    "off_beat": {"loop_start": 1111, "length": 4001},
    "short": {"loop_start": 3700, "length": 3841},
}


def check_loop(song, rate=RATE):
    """ファイルのループに従った再生と、続けて合成した音が一致することを確かめる。"""
    recording, samples = record(song, sample_rate=rate)
    count = recording.length + 3 * recording.loop.length
    assert difference(looped(recording, samples, count), mix(song, count, rate=rate)) <= 1
    assert np.abs(samples).max() > 0.01


@pytest.mark.parametrize("name", TIMBRES)
def test_timbre_loops(name):
    for place in PLACES.values():
        check_loop(make([track(name, *NOTES, **TIMBRES[name])], **place))


@pytest.mark.parametrize("items", [PAN, VIBRATO, BENT], ids=["pan", "vibrato", "bent"])
def test_other_curves_loop(items):
    for place in PLACES.values():
        check_loop(make([track("bell", *NOTES, **items)], **place))


def everything(**items):
    tracks = [
        track(name, *NOTES, **curves, **PAN, **VIBRATO, **BENT, mode="mono" if name == "bass" else "poly")
        for name, curves in TIMBRES.items()
    ]
    tracks.append({**busy_song()["tracks"][2], "notes": [(n * 240, 60, 36) for n in range(16)], **PAN})
    tempos = [{"start": 0, "bpm": 131}, {"start": 1920, "bpm": 90}]
    return make(tracks, **{"volume": 0.3, "tempos": tempos, **items})


@pytest.mark.parametrize("rate", [22050, 44100, 48000])
@pytest.mark.parametrize("place", PLACES)
def test_everything_loops(place, rate):
    check_loop(everything(**PLACES[place]), rate)


def test_any_position_and_track_matches():
    song = everything(loop_start=960)
    whole = mix(song, 300_000)
    parts = [mix(song, 777, start) for start in range(150_000, 150_000 + 777 * 6, 777)]
    assert np.allclose(np.concatenate(parts), whole[150_000 : 150_000 + 777 * 6], atol=1e-12)
    recording, samples = record(song)
    total = 0
    for item in song["tracks"]:
        part, alone = record(song, tracks=[item["id"]])
        assert part.loop == recording.loop
        total = total + alone
    assert np.allclose(total, samples)


@pytest.mark.parametrize(
    "curves",
    [
        {"pan_curve": [[0, -1], [960, 1]]},
        {"volume_curve": [[0, 1], [960, 0.3]]},
        {"pitch_curve": [[0, -12], [960, 0]]},
        {"modulation_curve": [[0, 2], [960, 0]]},
    ],
    ids=lambda curves: next(iter(curves)),
)
def test_tail_has_no_jump_at_the_seam(curves):
    """曲末をまたぐ余韻が、戻った位置の値へ急に変わらないことを確かめる。"""
    song = make([track("bell", (480, 480, 60), **curves)], loop_start=0, length=960)
    samples = mix(song, 3 * RATE)
    seam = RATE
    steps = np.abs(np.diff(samples, axis=0))
    around = np.r_[seam - 101 : seam - 1, seam : seam + 100]
    assert steps[around].max() > 0
    assert steps[seam - 1].max() <= steps[around].max()
    # 次の音が始まるまでの余韻は、ループしない場合と同じになる
    single = mix(make([track("bell", (480, 480, 60), **curves)], length=960), 3 * RATE)
    assert np.array_equal(samples[: seam + RATE // 2], single[: seam + RATE // 2])


def test_timbre_values_replace_the_tone():
    for name, curve in (("lead", "duty"), ("bass", "modulation"), ("organ", "brightness")):
        value = {"duty": 20, "modulation": 0.3, "brightness": 0.5}[curve]
        song = make([track(name, (0, 960, 69), **{f"{curve}_curve": [[0, value]]})])
        expected = retro_synth.render(
            ALL[name].document["tone"], 440.0, 1.0, RATE, RATE, {curve: value}
        )
        assert np.allclose(mix(song, RATE)[:, 0], expected[:RATE] * LEVEL, atol=1e-6)
        assert difference(mix(song, RATE), mix(make([track(name, (0, 960, 69))]), RATE)) > 100


def test_vibrato_restarts_for_each_note():
    items = {"vibrato_curve": [[0, 1]], "vibrato_rate": 4, "vibrato_delay": 0.25}
    samples = mix(make([track("organ", (0, 480, 69), (960, 480, 69), **items)]), 2 * RATE)[:, 0]
    assert np.allclose(samples[: RATE // 2], samples[RATE : RATE + RATE // 2], atol=1e-12)
    plain = mix(make([track("organ", (0, 480, 69))]), RATE // 2)[:, 0]
    assert np.allclose(samples[: RATE // 4], plain[: RATE // 4], atol=1e-6)
    times = np.maximum(np.arange(RATE // 2) / RATE - 0.25, 0)
    frequency = 440 * 2 ** (np.sin(2 * np.pi * 4 * times) / 12)
    expected = retro_synth.render(ALL["organ"].document["tone"], frequency, 1.0, RATE // 2, RATE)
    assert np.allclose(samples[: RATE // 2], expected[: RATE // 2] * LEVEL, atol=1e-6)


def test_pan_curve_is_added_and_limited():
    song = make([track("organ", (0, 960, 60), pan=0.5, pan_curve=[[0, 1, "step"], [480, -0.5]])])
    samples = mix(song, RATE)
    half = RATE // 2
    assert np.abs(samples[:half, 0]).max() < 1e-9 < np.abs(samples[:half, 1]).max()
    assert np.allclose(samples[half:, 0], samples[half:, 1])


def test_unsupported_expression_is_ignored():
    plain = make([track("wave", (0, 480, 60)), track("noise", (0, 480, 60))])
    used = make([
        track("wave", (0, 480, 60), duty_curve=[[0, 20]]),
        track("noise", (0, 480, 60), vibrato_curve=[[0, 1]]),
    ])  # fmt: skip
    assert np.array_equal(mix(plain, RATE), mix(used, RATE))
    found = expression_warnings(used, ALL)
    assert {(issue.code, issue.details["path"]) for issue in found} == {
        ("expression_ignored", "t_wave.duty_curve"),
        ("expression_ignored", "t_noise.vibrato_curve"),
    }
    assert expression_warnings(plain, ALL) == expression_warnings(used, {}) == []
    assert len(expression_warnings(used, ALL, ["t_wave"])) == 1
    assert len(expression_warnings(everything(), ALL)) == 1


def test_version_1_is_converted():
    old = validate({**raw_song(), "version": 1})
    assert old["version"] == 2 and old == validate({**raw_song(), "version": 2})
    melody, drums = old["tracks"]
    assert (melody["vibrato_rate"], melody["duty_curve"], drums["pan_curve"]) == (5.5, [], [])
    assert "duty_curve" not in drums


def test_edit_curve_keeps_the_tone_value_outside():
    song = make([track("lead", (0, 1920, 60)), track("wave", (0, 1920, 60))])

    def operation(path):
        return {"op": "edit_curve", "path": path, "from": 480, "to": 960, "points": [[480, 10]]}

    duty = ALL["lead"].document["tone"]["duty"]
    result = apply_operations(song, [operation("t_lead.duty_curve")], ALL).song
    curve = result["tracks"][0]["duty_curve"]
    assert curve == [[479, duty, "step"], [480, 10, "step"], [960, duty, "linear"]]
    for path, tones in (("t_lead.duty_curve", {}), ("t_wave.duty_curve", ALL)):
        with pytest.raises(ContentError) as caught:
            apply_operations(song, [operation(path)], tones)
        assert caught.value.issues[0].code == "out_of_range"


def test_midi_conversion():
    items = {"pan": 0.5, "pan_curve": [[0, -0.5], [1920, 1]], "vibrato_curve": [[0, 0.5], [1920, 2]]}
    song = make([track("lead", (0, 480, 60), **items, duty_curve=[[0, 20]])], loop_start=960, length=1920)
    messages = load(song)[1]
    pans, depths = controls(messages, 10), controls(messages, 1)
    # 曲末でも値を書くため、最後は曲線の終わりの値になる
    assert (pans[0], depths[0]) == ((0, 64), (0, 32))
    assert (pans[-1][1], depths[-1][1]) == (127, 127)
    assert 960 in dict(pans) and 960 in dict(depths)
    issue = next(i for i in create_midi(song, ALL).warnings if i.code == "expression_approximated")
    assert issue.details["value"] == ["vibrato_curve", "duty_curve"]
    # 使わない曲には、何も書かない
    plain = load(make([track("lead", (0, 480, 60))]))[1]
    assert not controls(plain, 1) and len(controls(plain, 10)) == 1


def test_analysis_explains_the_loop():
    tracks = [track("bell", (0, 2000, 60), (3360, 480, 64), pan_curve=[[0, -1], [3840, 1]]),
              track("lead", (0, 480, 60), volume_curve=[[0, 0.5]])]  # fmt: skip
    song = make(tracks, loop_start=0)
    result, _ = analyze_song(song, ALL, 0, song_end(song))
    recording, _ = record(song)
    assert result["loop"]["extension"] == pytest.approx(recording.loop.start / RATE, abs=0.001)
    assert (result["loop"]["cause"], result["loop"]["track"]) == ("tail", "t_bell")
    assert result["loop_gaps"] == [{"path": "t_bell.pan_curve", "end": 1, "start": -1}]
    crossing = make([track("bell", (0, 2000, 60))], loop_start=480, length=3840)
    assert analyze_song(crossing, ALL, 0, 3840)[0]["loop"]["cause"] == "crossing"
    plain = make([track("bell", (0, 480, 60))])
    result, _ = analyze_song(plain, ALL, 0, 1920)
    assert result["loop"] is None and "loop_gaps" not in result


def test_commands(run, tmp_path):
    run("create", "a/a.rmm.json")
    sources = [item for name in ("lead", "wave") for item in ("--input", str(TONES / f"{name}.rtone.json"))]
    run("import-tone", "a/a.rmm.json", "--revision", "1", *sources)
    notes = [{"start": "1:1", "length": 1920, "pitch": "C4"}]
    operations = [
        {"op": "set", "path": "loop_start", "value": 0},
        *({"op": "add_track", "track": {"id": f"t_{n}", "tone": n, "notes": notes}} for n in ("lead", "wave")),
        {"op": "edit_curve", "path": "t_lead.duty_curve", "from": "1:2", "to": "1:3", "points": [["1:2", 10]]},
        {"op": "set", "path": "t_wave.duty_curve", "value": [[0, 10]]},
    ]
    content = json.dumps({"operations": operations}).encode()
    code, document = run("edit", "a/a.rmm.json", "--revision", "2", "--operations", "-", stdin=content)
    assert (code, [item["code"] for item in document["warnings"]]) == (0, ["expression_ignored"])
    for command in (("check",), ("analyze",), ("render", "--output", "a.wav")):
        code, document = run(command[0], "a/a.rmm.json", *command[1:])
        assert (code, [item["code"] for item in document["warnings"]]) == (0, ["expression_ignored"])
    result = run("show", "a/a.rmm.json")[1]["result"]
    assert result["tracks"][0]["duty_curve_points"] == 3


def test_operations_without_the_outer_object_show_the_shape(run):
    run("create", "a/a.rmm.json")
    code, document = run(
        "edit", "a/a.rmm.json", "--revision", "1", "--operations", "-", stdin=b"[]"
    )
    assert code == 1 and '{ "operations"' in document["errors"][0]["message"]


def test_errors_show_where_a_field_belongs():
    song = make([track("lead", (0, 480, 60))])
    identifier = song["tracks"][0]["id"]
    for path, words in (
        (f"{identifier}.legato", "音符の項目"),
        (f"{identifier}.reverb_settings.time", "reverb_settings.time と書きます"),
        ("n1.duty_curve", "トラックの項目"),
    ):
        with pytest.raises(ContentError) as caught:
            apply_operations(song, [{"op": "set", "path": path, "value": 1}], ALL)
        assert words in caught.value.issues[0].message
    curve = {"op": "set", "path": f"{identifier}.duty_curve", "value": [[0, 25, "steps"]]}
    with pytest.raises(ContentError) as caught:
        apply_operations(song, [curve], ALL)
    assert caught.value.issues[0].details["value"] == "steps"


@pytest.mark.parametrize("name", sorted(ALL))
def test_shown_timbre_value_does_not_change_the_sound(name):
    """結果に示す音色の値を曲線に書いても、曲線がないときと同じ音になることを確かめる。"""
    values = timbre_values(ALL[name])
    plain = make([track(name, (0, 480, 60))])
    curves = {key: [[0, value]] for key, value in values.items()}
    curved = make([track(name, (0, 480, 60), **curves)])
    assert difference(mix(plain, RATE), mix(curved, RATE)) <= 1
