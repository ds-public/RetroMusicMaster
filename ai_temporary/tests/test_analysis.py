"""分析の値を、既知の曲から求めた値と比べる。"""

import math

import pytest
import retro_synth
from test_synthesis import ALL, RATE, busy_song, make, record, track

from retro_music_master.song.document import song_end
from retro_music_master.synthesis.analysis import analyze_song


def analyze(song, start=0, end=None, **options):
    return analyze_song(song, ALL, start, song_end(song) if end is None else end, **options)


def test_score_values():
    tracks = [
        track("lead", (0, 480, 72), (480, 240, 76), (1920, 2880, 60)),
        track("organ", (0, 1920, 48), (0, 960, 72)),
        track("noise", (0, 1920, 50)),
        {"id": "d", "type": "drum", "keys": [{"key": 36, "tone": "bass"}], "notes": [(0, 60, 36)]},
    ]
    song = make(tracks, meters=[{"start": 0, "beats": 4, "unit": 4}, {"start": 1920, "beats": 6, "unit": 8}])
    result, warnings = analyze(song, score_only=True)
    assert result["duration"] == 5.0 and warnings == []
    assert "peak_db" not in result and "level_db" not in result["bars"][0]
    first, second, third = result["bars"]
    # 音高のない音色とドラムは、和音に含めない。同じ高さは1つにまとめる
    assert first["beats"] == [["C3", "C5"], ["C3", "C5", "E5"], ["C3"], ["C3"]]
    assert first["tracks"]["t_lead"] == {"notes": 2, "lowest": "C5", "highest": "E5"}
    assert first["tracks"]["d"] == {"notes": 1, "lowest": "C2", "highest": "C2"}
    assert (second["bar"], second["beats"]) == (2, [["C4"]] * 6)
    assert set(second["tracks"]) == {"t_lead"}
    assert third["tracks"] == {}


def test_partial_ranges():
    song = make([track("lead", (0, 1440, 72), (1440, 480, 74), (1920, 1920, 76))])
    bars = analyze(song, 500, 2400, score_only=True)[0]["bars"]
    assert [bar["bar"] for bar in bars] == [1, 2]
    assert bars[0]["beats"] == [["C5"], ["D5"]]
    assert bars[0]["tracks"]["t_lead"]["notes"] == 1
    assert len(bars[1]["beats"]) == 1


def test_clashes():
    def clashes(*tracks):
        return analyze(make(list(tracks)), score_only=True)[0]["clashes"]

    low = track("organ", (480, 480, 64))
    assert clashes(track("lead", (0, 600, 65)), low) == [
        {"at": "1:2", "length": 120, "notes": ["n2", "n1"], "names": ["E4", "F4"],
         "tracks": ["t_organ", "t_lead"]}
    ]  # fmt: skip
    assert clashes(track("lead", (0, 599, 65)), track("organ", (480, 480, 64))) == []
    assert clashes(track("lead", (0, 960, 66)), track("organ", (480, 480, 64))) == []
    assert clashes(track("noise", (0, 960, 65)), track("organ", (480, 480, 64))) == []


def test_levels_match_calculation():
    # 1小節（2秒）の持続音。実効値は、合成した波形と音量の規則から求める
    song = make([track("organ", (0, 1920, 60, 127), pan=-1, volume=0.8), track("lead", (1920, 1920, 60))])
    result, _ = analyze(song)
    wave = retro_synth.render(ALL["organ"].document["tone"], 440 * 2 ** (-9 / 12), 1.0, 2 * RATE, RATE)
    rms = math.sqrt((wave[: 2 * RATE] ** 2).mean() / 2) * 0.8**2
    expected = 20 * math.log10(rms)
    assert result["bars"][0]["level_db"] == pytest.approx(expected, abs=0.06)
    assert result["bars"][0]["tracks"]["t_organ"]["level_db"] == pytest.approx(expected, abs=0.06)
    assert result["bars"][1]["tracks"]["t_organ"]["notes"] == 0


@pytest.mark.parametrize("items", [{}, {"loop_start": 960}, {"volume": 1, "loop_start": 0}])
def test_peak_matches_render(items):
    song = busy_song(**items)
    result, warnings = analyze(song)
    recording, _ = record(song)
    assert result["peak_db"] == round(20 * math.log10(recording.peak), 1)
    assert (result["clipping"], result["safe_volume"]) == (recording.clipping, recording.safe_volume)
    assert warnings == recording.warnings()


def test_silence_and_missing_tones():
    song = make([track("lead", (0, 480, 60)), track("bell")])
    result, _ = analyze_song(song, {}, 0, 1920)
    assert (result["peak_db"], result["bars"][0]["level_db"]) == (None, None)
    assert result["bars"][0]["beats"][0] == ["C4"]
    assert result["bars"][0]["tracks"]["t_lead"]["level_db"] is None


def test_long_songs_are_returned_in_parts():
    song = make([track("lead", *((n * 1920, 480, 60) for n in range(40)))])
    result, _ = analyze(song, score_only=True)
    assert (len(result["bars"]), result["next_from"]) == (32, "33:1")
    result, _ = analyze(song, 32 * 1920, score_only=True)
    assert (len(result["bars"]), result["bars"][0]["bar"]) == (8, 33)
    assert "next_from" not in result


def test_command(run, tmp_path):
    from test_references import SONG

    code, document = run("analyze", str(SONG), "--track", "t_lead", "--from", "2:1", "--to", "3:1")
    result = document["result"]
    assert (code, result["range"], [bar["bar"] for bar in result["bars"]]) == (0, [1920, 3840], [2])
    assert set(result["bars"][0]["tracks"]) == {"t_lead"}
    for options in (("--to", "99:1"), ("--from", "x")):
        assert run("analyze", str(SONG), *options)[0] == 2
    assert run("analyze", str(SONG), "--track", "x")[0] == 1
