"""第 2 版の滑りとレガートと、ループの継ぎ目を確かめる。"""

import numpy as np
import pytest
import retro_synth
from helpers import note, raw_song
from test_expression import LEVEL, PLACES, TIMBRES, VIBRATO, check_loop
from test_midi import controls, load, notes_of
from test_synthesis import ALL, RATE, difference, make, mix, record, track

from retro_music_master.issues import ContentError
from retro_music_master.output.midi import create_midi
from retro_music_master.song.document import song_end, validate
from retro_music_master.song.expression import expression_warnings
from retro_music_master.song.operations import apply_operations
from retro_music_master.synthesis.analysis import analyze_song

HALF = RATE // 2
# 120 tick の標本数。合成と同じく、端数は四捨五入する
SLIDE = int(RATE / 8 + 0.5)


def build(*notes, mode="mono", tone="organ", items=None, **options):
    """(開始, 長さ, 音高, 追加の項目) の音符から、1トラックの曲を作る。"""
    song = make([track(tone, *(values[:3] for values in notes), mode=mode, **(items or {}))], **options)
    extra = [values[3] if len(values) > 3 else {} for values in notes]
    for target, values in zip(song["tracks"][0]["notes"], extra, strict=True):
        target.update(values)
    return validate(song)


def sound(tone, pitches, length):
    """標本ごとの音高から、直接合成した音を返す。"""
    frequency = 440 * 2 ** ((np.asarray(pitches) - 69) / 12)
    return retro_synth.render(ALL[tone].document["tone"], frequency, 1.0, length, RATE) * LEVEL


GLIDE, LEGATO = {"glide": 120}, {"legato": True}
BOTH = {**GLIDE, **LEGATO}


def test_glide_follows_the_previous_note():
    song = build((0, 480, 60), (960, 480, 72, GLIDE))
    pitches = 72 - 12 * np.clip(1 - np.arange(HALF) / SLIDE, 0, 1)
    assert np.allclose(mix(song, HALF, RATE)[:, 0], sound("organ", pitches, HALF)[:HALF], atol=1e-6)
    # 前の音がなければ滑らない。音符より長い指定は、音符の終わりまでとする
    assert np.array_equal(mix(build((0, 480, 60, GLIDE)), RATE), mix(build((0, 480, 60)), RATE))
    long, exact = (build((0, 480, 60), (480, 240, 64, {"glide": n})) for n in (9999, 240))
    assert np.array_equal(mix(long, RATE), mix(exact, RATE))


def test_glide_in_chords_needs_a_source():
    plain = build((0, 480, 60), (480, 480, 64), mode="poly")
    ignored = build((0, 480, 60), (480, 480, 64, GLIDE), mode="poly")
    used = build((0, 480, 60), (480, 480, 64, {**GLIDE, "glide_from": 60}), mode="poly")
    assert np.array_equal(mix(plain, RATE), mix(ignored, RATE))
    assert difference(mix(plain, RATE), mix(used, RATE)) > 100
    assert [issue.details["value"] for issue in expression_warnings(ignored, ALL)] == [["n2"]]
    assert expression_warnings(used, ALL) == []


def test_legato_does_not_restart_the_tone():
    song = build((0, 480, 60), (480, 480, 67, LEGATO), (960, 480, 64, BOTH), tone="bell")
    pitches = np.r_[np.full(HALF, 60.0), np.full(HALF, 67.0), np.full(HALF, 64.0)]
    pitches[2 * HALF : 2 * HALF + SLIDE] += 3 * (1 - np.arange(SLIDE) / SLIDE)
    expected = sound("bell", pitches, 3 * HALF)
    assert np.allclose(mix(song, len(expected))[:, 0], expected, atol=1e-6)
    struck = build((0, 480, 60), (480, 480, 67), (960, 480, 64, GLIDE), tone="bell")
    assert difference(mix(song, 3 * HALF), mix(struck, 3 * HALF)) > 100


def test_legato_velocity_changes_smoothly():
    raw = build((0, 480, 60), (480, 480, 60, LEGATO))
    raw["tracks"][0]["notes"][1]["velocity"] = 50
    song = validate(raw)
    ratio = mix(song, RATE)[:, 0]
    base = sound("organ", np.full(RATE, 60.0), RATE)[:RATE]
    fade = round(0.002 * RATE)
    assert np.allclose(ratio[:HALF], base[:HALF], atol=1e-6)
    assert np.allclose(ratio[HALF + fade :], base[HALF + fade :] / 4, atol=1e-6)
    assert np.abs(np.diff(ratio[HALF - 1 : HALF + fade])).max() <= np.abs(np.diff(base)).max() * 1.2


def test_legato_needs_adjacent_mono_notes():
    apart = build((0, 479, 60), (480, 480, 67, LEGATO))
    poly = build((0, 480, 60), (480, 480, 67, LEGATO), mode="poly")
    for song in (apart, poly):
        issue = expression_warnings(song, ALL)[0]
        assert (issue.code, issue.details["path"]) == ("expression_ignored", "t_organ.notes")
    assert difference(mix(apart, RATE), mix(build((0, 479, 60), (480, 480, 67)), RATE)) == 0


# 開始点（960 など）の前後に、滑りとレガートを置く
PATTERNS = {
    "glide": ((0, 480, 60, GLIDE), (480, 480, 67, GLIDE), (960, 900, 72, GLIDE), (2400, 1440, 55, GLIDE)),
    "legato": ((0, 480, 60, LEGATO), (480, 480, 67, LEGATO), (960, 900, 72, LEGATO),
               (1860, 540, 60, LEGATO), (2400, 1440, 55, LEGATO)),
    "both": ((0, 480, 60, BOTH), (480, 480, 67, BOTH), (960, 900, 72, BOTH),
             (1860, 540, 60, BOTH), (2400, 1440, 55, BOTH)),
    # 開始点をまたぐ音の後から、つなごうとする音
    "crossing": ((0, 1200, 60), (1200, 660, 67, BOTH), (1860, 1980, 72, BOTH)),
    # 開始点の音が短く、次の音へつながる
    "chain": ((0, 960, 60), (960, 60, 67, BOTH), (1020, 60, 72, BOTH), (1080, 2760, 64, BOTH)),
    "explicit": ((0, 480, 60), (960, 900, 72, {**GLIDE, "glide_from": 48}), (2400, 1440, 55, GLIDE)),
}  # fmt: skip


@pytest.mark.parametrize("pattern", PATTERNS)
@pytest.mark.parametrize("place", PLACES)
def test_phrases_loop(pattern, place):
    for tone in ("bell", "lead", "bass"):
        check_loop(build(*PATTERNS[pattern], tone=tone, **PLACES[place]))


@pytest.mark.parametrize("pattern", PATTERNS)
@pytest.mark.parametrize("rate", [22050, 48000])
def test_phrases_loop_with_everything(pattern, rate):
    tempos = [{"start": 0, "bpm": 131}, {"start": 1000, "bpm": 90}]
    for tone in ("bell", "lead"):
        items = {**TIMBRES[tone], **VIBRATO, "pan_curve": [[0, -1], [3840, 1]], "pitch_curve": [[0, -3], [3840, 5]]}
        for place in PLACES.values():
            check_loop(build(*PATTERNS[pattern], tone=tone, items=items, tempos=tempos, **place), rate)


def test_loop_is_extended_only_for_different_glides():
    def loop(*notes, start=960):
        song = build(*notes, loop_start=start, length=3840)
        result, _ = analyze_song(song, ALL, 0, song_end(song))
        assert result["loop"]["extension"] == pytest.approx(
            (record(song)[0].loop.start / RATE) - start / 960, abs=0.001
        )
        return result["loop"]["cause"], result["loop"]["extension"]

    tail = retro_synth.release_time(ALL["organ"].document["tone"])
    first, last = (0, 480, 60), (1920, 960, 67)
    assert loop(first, (960, 480, 72, GLIDE), last) == ("glide", pytest.approx(0.5 + tail, abs=0.001))
    # 高さが同じか、滑り始める高さを書いた場合は、延ばさない
    assert loop(first, (960, 480, 72, GLIDE), (1920, 960, 60))[1] == 0
    assert loop(first, (960, 480, 72, {**GLIDE, "glide_from": 70}), last)[1] == 0
    assert loop(first, (960, 480, 72), last)[1] == 0


def test_blocks_do_not_affect_samples():
    song = build(*PATTERNS["both"], tone="bell", loop_start=960)
    whole = mix(song, 200_000)
    parts = [mix(song, 777, start) for start in range(80_000, 80_000 + 777 * 9, 777)]
    assert np.array_equal(np.concatenate(parts), whole[80_000 : 80_000 + 777 * 9])


def errors(raw):
    with pytest.raises(ContentError) as caught:
        validate(raw)
    return {(issue.code, issue.details["path"]) for issue in caught.value.issues}


def test_fields_are_validated_and_compact():
    def raw(number, **items):
        result = raw_song()
        result["tracks"][0 if number < 3 else 1]["notes"][0].update(items)
        return result

    melody = validate(raw(1, glide=0, glide_from=None, legato=False))["tracks"][0]["notes"][0]
    assert melody == note(1, 0, 480, 72)
    full = validate(raw(1, legato=True, glide_from=60, glide=10))["tracks"][0]["notes"][0]
    assert list(full) == ["id", "start", "length", "pitch", "velocity", "glide", "glide_from", "legato"]
    assert errors(raw(1, glide=-1)) == {("out_of_range", "n1.glide")}
    assert errors(raw(1, glide_from=23)) == {("out_of_range", "n1.glide_from")}
    assert errors(raw(1, legato=1)) == {("invalid_type", "n1.legato")}
    [(code, path)] = errors(raw(3, glide=10))
    assert code == "unknown_field" and path.endswith(".glide")


def test_connected_notes_are_limited_to_60_seconds():
    notes = [(n * 9600, 9600, 60 + n % 2, LEGATO) for n in range(7)]
    with pytest.raises(ContentError) as caught:
        build(*notes)
    assert [(i.code, i.details["path"]) for i in caught.value.issues] == [("out_of_range", "n7.legato")]
    # 開始点で切れるため、収まる
    assert build(*notes, loop_start=9600 * 3)


def test_operations():
    song = build((0, 480, 60), (480, 480, 64), length=3840)
    song["tracks"].append({**raw_song()["tracks"][1], "keys": [{"key": 66, "tone": "noise"}], "notes": []})
    song = validate(song)
    result = apply_operations(song, [
        {"op": "update_notes", "notes": [{"id": "n2", "glide": 60, "glide_from": "B3", "legato": True}]},
        {"op": "copy_notes", "track": "t_organ", "from": 480, "to": 960, "at": 960, "semitones": 2},
        {"op": "copy_notes", "track": "t_organ", "from": 960, "to": 1440, "at": 0, "to_track": "drums"},
        {"op": "add_notes", "track": "t_organ", "notes": [{"start": 1440, "length": 60, "pitch": 60, "glide": 5}]},
        {"op": "set", "path": "n1.legato", "value": True},
        {"op": "unset", "path": "n1.legato"},
    ])  # fmt: skip
    organ, drums = (item["notes"] for item in result.song["tracks"])
    assert organ[0] == note(1, 0, 480, 60)
    assert organ[1] == {**note(2, 480, 480, 64), "glide": 60, "glide_from": 59, "legato": True}
    assert organ[2] == {**note(3, 960, 480, 66), "glide": 60, "glide_from": 61, "legato": True}
    assert drums == [note(4, 0, 480, 66)]
    assert organ[3]["glide"] == 5
    with pytest.raises(ContentError) as caught:
        apply_operations(result.song, [{"op": "update_notes", "notes": [{"id": "n4", "glide": 5}]}])
    assert caught.value.issues[0].code == "unknown_field"


def test_midi_conversion():
    song = build((0, 480, 60), (480, 480, 67, BOTH), (960, 480, 64), (1440, 480, 76, GLIDE), tone="lead")
    items = load(song)[1]
    assert notes_of(items)[1] == (480, 480, 67, 100)
    assert controls(items, 68) == [(0, 0), (480, 127), (960, 0)]
    bends = {tick: message.pitch for tick, message in items if message.type == "pitchwheel"}
    assert bends[0] == 0 and bends[600] == 0 and bends[1560] == 0
    assert bends[480] == round(-7 / 12 * 8192) and bends[1440] == -8192
    issue = next(i for i in create_midi(song, ALL).warnings if i.code == "expression_approximated")
    assert issue.details["value"] == ["glide", "legato"]
    # 1オクターブを超える滑りでは、変化幅を広げる
    wide = load(build((0, 480, 48), (480, 480, 64, GLIDE), tone="lead"))[1]
    assert controls(wide, 6) == [(0, 24)]
    assert {t: m.pitch for t, m in wide if m.type == "pitchwheel"}[480] == round(-16 / 24 * 8192)
    # ループの最初の音は、曲末の音から滑る
    looped = load(build((0, 480, 60, GLIDE), (480, 480, 65), tone="lead", loop_start=0))[1]
    assert {t: m.pitch for t, m in looped if m.type == "pitchwheel"}[0] == round(5 / 12 * 8192)
    plain = load(build((0, 480, 60), (480, 480, 65), tone="lead"))[1]
    assert not controls(plain, 68) and not any(m.type == "pitchwheel" for _, m in plain)
