"""曲の検証を確かめる。"""

import json
import re
from pathlib import Path

import pytest
from helpers import note, raw_song, song, tone_entry

from retro_music_master.issues import ContentError
from retro_music_master.json_text import format_json, parse
from retro_music_master.song.document import song_end, new_song, validate

DOCUMENT = Path(__file__).resolve().parents[2] / "documents/04-SongFormat.md"


def errors(raw):
    with pytest.raises(ContentError) as caught:
        validate(raw)
    return {(issue.code, issue.details.get("path")) for issue in caught.value.issues}


def test_documented_example_is_normalized():
    text = re.search(r"```json\n(.*?)```", DOCUMENT.read_text(encoding="utf-8"), re.S).group(1)
    # 説明用に省略されたハッシュを補う
    raw = json.loads(re.sub(r'"([0-9a-f]{8})…"', lambda m: f'"{m[1]}{"0" * 56}"', text))
    result = validate(raw)
    # 記述例にはすべての項目があり、検証で変わらない。項目の並びも同じにする
    assert format_json(result) == format_json(raw)


def test_omitted_fields_get_defaults():
    result = song()
    assert (result["volume"], result["length"], result["loop_start"]) == (0.5, None, None)
    assert result["tempos"] == [{"start": 0, "bpm": 120}]
    melody, drums = result["tracks"]
    assert (melody["name"], melody["mode"], melody["midi_program"]) == ("melody", "poly", 81)
    assert drums["keys"] == [{"key": 36, "tone": "kick", "pitch": 69, "volume": 1}]
    assert "pitch_curve" not in drums and "tone" not in drums
    assert parse(format_json(result).encode()) == result


def test_notes_are_written_one_per_line_in_order():
    tracks = raw_song()["tracks"]
    tracks[0]["notes"] = [note(3, 480, 10, 60), note(1, 0, 10, 70), note(2, 0, 10, 60)]
    result = song(tracks=tracks[:1])
    assert [item["id"] for item in result["tracks"][0]["notes"]] == ["n2", "n1", "n3"]
    lines = format_json(result).splitlines()
    assert sum('"velocity"' in line for line in lines) == 3


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ({"format": "other"}, ("out_of_range", "format")),
        ({"version": 3}, ("unsupported_version", "version")),
        ({"unknown": 1}, ("unknown_field", "unknown")),
        ({"volume": 1.5}, ("out_of_range", "volume")),
        ({"volume": "1"}, ("invalid_type", "volume")),
        ({"volume": True}, ("invalid_type", "volume")),
        ({"volume": float("inf")}, ("out_of_range", "volume")),
        ({"length": float("inf")}, ("out_of_range", "length")),
        ({"name": float("inf")}, ("invalid_type", "name")),
        ({"name": ""}, ("out_of_range", "name")),
        ({"name": "a\nb"}, ("out_of_range", "name")),
        ({"memo": "\ud800"}, ("out_of_range", "memo")),
        ({"length": 1.5}, ("invalid_type", "length")),
        ({"length": "2:1"}, ("invalid_type", "length")),
        ({"length": 719}, ("out_of_range", "n2.length")),
        ({"loop_start": 1920}, ("out_of_range", "loop_start")),
        ({"next_note": 3}, ("out_of_range", "next_note")),
        ({"revision": 0}, ("out_of_range", "revision")),
        ({"tempos": []}, ("out_of_range", "tempos")),
        ({"tempos": [{"start": 480, "bpm": 120}]}, ("out_of_range", "tempos")),
        ({"tempos": [{"start": 0, "bpm": 19}]}, ("out_of_range", "tempos.1.bpm")),
        ({"tempos": [{"start": 0, "bpm": 120}] * 2}, ("duplicate_id", "tempos")),
        ({"meters": [{"start": 0, "beats": 4, "unit": 3}]}, ("out_of_range", "meters.1.unit")),
        (
            {"meters": [{"start": 0, "beats": 4, "unit": 4}, {"start": 960, "beats": 3, "unit": 4}]},
            ("meter_not_at_bar", "meters"),
        ),
        ({"tones": [tone_entry("lead")] * 2}, ("duplicate_id", "tones")),
        ({"tones": [{**tone_entry("lead"), "file": "../x"}]}, ("out_of_range", "tones.1.file")),
        ({"tones": [tone_entry("con")]}, ("out_of_range", "tones.1.id")),
        ({"tones": [tone_entry("kick")]}, ("unknown_reference", "melody.tone")),
        ({"tones": [tone_entry("lead")]}, ("unknown_reference", "drums.keys.1.tone")),
        ({"tracks": {}}, ("invalid_type", "tracks")),
    ],
)
def test_invalid_songs(items, expected):
    assert expected in errors(raw_song(**items))


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ({"id": "volume"}, ("out_of_range", "tracks.1.id")),
        ({"id": "n1"}, ("out_of_range", "tracks.1.id")),
        ({"id": "Melody"}, ("out_of_range", "tracks.1.id")),
        ({"type": "drum"}, ("unknown_field", "melody.tone")),
        ({"type": []}, ("invalid_type", "melody.type")),
        ({"mode": "solo"}, ("out_of_range", "melody.mode")),
        ({"midi_program": 0}, ("out_of_range", "melody.midi_program")),
        ({"pan": -1.1}, ("out_of_range", "melody.pan")),
        ({"pitch_curve": [[0, 13]]}, ("out_of_range", "melody.pitch_curve.1")),
        ({"volume_curve": [[0, 1], [0, 0]]}, ("duplicate_id", "melody.volume_curve")),
        ({"volume_curve": [[0, 1, "curve"]]}, ("out_of_range", "melody.volume_curve.1")),
        ({"volume_curve": [[0]]}, ("invalid_type", "melody.volume_curve.1")),
        ({"volume_curve": [[0, 1, []]]}, ("out_of_range", "melody.volume_curve.1")),
        ({"notes": [note(1, 0, 10, 23)]}, ("out_of_range", "n1.pitch")),
        ({"notes": [note(1, 0, 10, 120)]}, ("out_of_range", "n1.pitch")),
        ({"notes": [note(1, 0, 0, 60)]}, ("out_of_range", "n1.length")),
        ({"notes": [note(1, -1, 10, 60)]}, ("out_of_range", "n1.start")),
        ({"notes": [note(1, 0, 10, 60, 0)]}, ("out_of_range", "n1.velocity")),
        ({"notes": [note(1, 0, 10, "C4")]}, ("invalid_type", "n1.pitch")),
        ({"notes": [note(3, 0, 10, 60)]}, ("duplicate_id", "tracks")),
        ({"notes": [{"id": "n1", "start": 0, "length": 1}]}, ("missing_field", "n1.pitch")),
        ({"notes": [{"start": 0, "length": 1, "pitch": 60}]}, ("missing_field", "melody.notes.1.id")),
        ({"notes": [1]}, ("invalid_type", "melody.notes.1")),
    ],
)
def test_invalid_tracks(items, expected):
    raw = raw_song()
    raw["tracks"][0].update(items)
    assert expected in errors(raw)


def test_overlaps():
    def check(mode, *notes):
        raw = raw_song()
        raw["tracks"] = [{"id": "melody", "tone": "lead", "mode": mode, "notes": list(notes)}]
        validate(raw)

    check("poly", note(1, 0, 480, 60), note(2, 480, 480, 60), note(3, 0, 960, 64))
    check("mono", note(1, 0, 480, 60), note(2, 480, 480, 64))
    with pytest.raises(ContentError) as caught:
        check("poly", note(1, 0, 481, 60), note(2, 480, 480, 60))
    assert caught.value.issues[0].details == {"path": "melody", "value": ["n1", "n2"]}
    assert "1:2 の C4" in caught.value.issues[0].message
    with pytest.raises(ContentError):
        check("mono", note(1, 0, 481, 60), note(2, 480, 480, 64))
    # 間に短い音があっても、長い音との重なりを見落とさない
    with pytest.raises(ContentError) as caught:
        check("mono", note(1, 0, 960, 60), note(2, 100, 10, 62), note(3, 500, 10, 64))
    assert [issue.details["value"] for issue in caught.value.issues] == [["n1", "n2"], ["n1", "n3"]]


def test_unassigned_drum_key():
    raw = raw_song()
    raw["tracks"][1]["notes"].append(note(4, 0, 10, 38))
    assert errors(raw) == {("unassigned_key", "n4.pitch")}


def test_song_end():
    assert song_end(song()) == 1920
    assert song_end(song(length=720)) == 720
    assert song_end(song(tracks=[], meters=[{"start": 0, "beats": 3, "unit": 4}])) == 1440


def test_limits():
    minute = 60 * 2 * 480
    tracks = raw_song()["tracks"]
    assert song_end(song(length=20 * minute)) == 20 * minute
    assert ("out_of_range", "length") in errors(raw_song(length=20 * minute + 1))
    # 途中で遅くなる曲でも、秒数で判定する
    slow = [{"start": 0, "bpm": 120}, {"start": 480, "bpm": 60}]
    tracks[0]["notes"] = [note(1, 0, minute, 60)]
    assert song(tracks=tracks)
    assert errors(raw_song(tracks=tracks, tempos=slow)) == {("out_of_range", "n1.length")}
    many = [{"id": f"t{number}", "tone": "lead"} for number in range(17)]
    assert len(song(tracks=many[:16])["tracks"]) == 16
    assert errors(raw_song(tracks=many)) == {("out_of_range", "tracks")}


@pytest.mark.parametrize(
    "content",
    [b"", b"{", b'{"a": 1, "a": 2}', b"[NaN]", b"\xff", b"[" * 100_000, b"1" * 5000],
)
def test_unreadable_json(content):
    with pytest.raises(ContentError) as caught:
        parse(content)
    assert caught.value.issues[0].code == "invalid_json"


def test_bom_is_accepted():
    assert parse(b"\xef\xbb\xbf[1]") == [1]


@pytest.mark.parametrize("value", [None, [], 1, "x"])
def test_songs_must_be_objects(value):
    assert errors(value) == {("invalid_type", "")}


@pytest.mark.parametrize("minutes", [0, 21, 1.5])
def test_maximum_minutes_range(minutes):
    raw = {**new_song("曲"), "maximum_minutes": minutes}
    with pytest.raises(ContentError) as error:
        validate(raw)
    assert error.value.issues[0].details["path"] == "maximum_minutes"


def test_length_is_limited_by_the_song():
    """120 BPM の 1 分は 57,600 tick。項目のない曲は 20 分とする。"""
    raw = {name: item for name, item in new_song("曲").items() if name != "maximum_minutes"}
    assert validate(raw)["maximum_minutes"] == 20
    assert validate({**raw, "length": 57_600 * 20})
    assert validate({**raw, "maximum_minutes": 1, "length": 57_600})
    with pytest.raises(ContentError) as error:
        validate({**raw, "maximum_minutes": 1, "length": 57_601})
    issue = error.value.issues[0]
    assert (issue.code, issue.details["allowed"]) == ("out_of_range", [0, 60])
