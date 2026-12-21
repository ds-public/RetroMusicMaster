"""編集操作を確かめる。"""

import copy

import pytest
from helpers import note, raw_song, song

from retro_music_master.issues import ContentError
from retro_music_master.song.document import validate
from retro_music_master.song.operations import apply_operations


def apply(*operations, source=None):
    source = source or song()
    before = copy.deepcopy(source)
    try:
        return apply_operations(source, list(operations))
    finally:
        assert source == before


def failure(*operations, source=None):
    with pytest.raises(ContentError) as caught:
        apply(*operations, source=source)
    issue = caught.value.issues[0]
    return issue.code, issue.details.get("path"), issue.details.get("operation")


def notes(result, track=0):
    names = ("id", "start", "length", "pitch", "velocity")
    return [tuple(item[name] for name in names) for item in result.song["tracks"][track]["notes"]]


def test_documented_example():
    track = {"id": "theme", "tone": "lead", "mode": "mono"}
    added = [
        {"start": "1:1", "length": 480, "pitch": "C5"},
        {"start": "1:2", "length": 240, "pitch": "E5", "velocity": 110},
    ]
    result = apply(
        {"op": "add_track", "track": track},
        {"op": "add_notes", "track": "theme", "notes": added},
        {"op": "copy_notes", "track": "theme", "from": "1:1", "to": "2:1", "at": "2:1", "times": 3},
    )
    expected = [(start * 1920, start * 1920 + 480) for start in range(4)]
    assert [item[1] for item in notes(result, 2)] == [tick for pair in expected for tick in pair]
    assert notes(result, 2)[:2] == [("n10", 0, 480, 72, 100), ("n11", 480, 240, 76, 110)]
    assert [len(item["notes"]) for item in result.added] == [0, 2, 6]
    assert result.song["next_note"] == 18


def test_set_converts_positions_and_names():
    result = apply(
        {"op": "set", "path": "n2.pitch", "value": "F5"},
        {"op": "set", "path": "length", "value": "9:1"},
        {"op": "set", "path": "loop_start", "value": "2:1"},
        {"op": "set", "path": "melody.volume_curve", "value": [["2:1", 0.5], [0, 1, "step"]]},
        {"op": "set", "path": "tempos", "value": [{"start": 0, "bpm": 90.12345}]},
    )
    assert notes(result)[1][3] == 77
    assert (result.song["length"], result.song["loop_start"]) == (15360, 1920)
    curve = result.song["tracks"][0]["volume_curve"]
    assert curve == [[0, 1, "step"], [1920, 0.5, "linear"]]
    assert result.song["tempos"][0]["bpm"] == 90.123
    assert result.changed[0] == {"operation": 1, "path": "n2.pitch", "before": 76, "after": 77}


def test_meter_positions_follow_previous_rows_and_operations():
    meters = [
        {"start": 0, "beats": 6, "unit": 8},
        {"start": "3:1", "beats": 3, "unit": 4},
        {"start": "5:1", "beats": 4, "unit": 4},
    ]
    result = apply(
        {"op": "set", "path": "meters", "value": meters},
        {
            "op": "add_notes",
            "track": "melody",
            "notes": [{"start": "2:6", "length": 10, "pitch": "C4"}],
        },
    )
    assert [item["start"] for item in result.song["meters"]] == [0, 2880, 5760]
    assert notes(result)[-1][1] == 2640


def test_unset_restores_defaults():
    source = song(volume=0.1, length=1920)
    result = apply(
        {"op": "set", "path": "melody.name", "value": "主旋律"},
        {"op": "unset", "path": "melody.name"},
        {"op": "unset", "path": "volume"},
        {"op": "unset", "path": "length"},
        source=source,
    )
    assert result.song["tracks"][0]["name"] == "melody"
    assert (result.song["volume"], result.song["length"]) == (0.5, None)


@pytest.mark.parametrize(
    "path",
    ["revision", "next_note", "engine_version", "format", "tones", "tracks", "melody.id",
     "melody.type", "melody.notes", "n1.id", "melody", "n1"],
)
def test_managed_values_cannot_be_set(path):
    assert failure({"op": "set", "path": path, "value": 1}) == ("out_of_range", path, 1)


def test_tracks_are_moved_and_removed():
    added = {
        "op": "add_track",
        "index": 1,
        "track": {"id": "bass", "tone": "lead", "notes": [{"start": 0, "length": 1, "pitch": 30}]},
    }
    result = apply(
        added, {"op": "move_track", "id": "drums", "index": 1}, {"op": "remove_track", "id": "melody"}
    )
    assert [track["id"] for track in result.song["tracks"]] == ["drums", "bass"]
    assert result.added == [{"operation": 1, "track": "bass", "notes": ["n10"]}]
    assert result.removed == [{"operation": 3, "track": "melody", "notes": ["n1", "n2"]}]


def test_drum_keys():
    result = apply(
        {"op": "set_key", "track": "drums", "key": "D2", "tone": "lead", "pitch": "C3"},
        {"op": "set_key", "track": "drums", "key": 36, "volume": 0.5},
        {"op": "add_notes", "track": "drums", "notes": [{"start": 0, "length": 9, "pitch": "D2"}]},
    )
    assert result.song["tracks"][1]["keys"] == [
        {"key": 36, "tone": "kick", "pitch": 69, "volume": 0.5},
        {"key": 38, "tone": "lead", "pitch": 48, "volume": 1},
    ]
    remove = {"op": "remove_key", "track": "drums", "key": 36}
    assert failure(remove) == ("key_in_use", "key", 1)
    assert apply({"op": "remove_notes", "ids": ["n3"]}, remove).song["tracks"][1]["keys"] == []
    assert failure({"op": "set_key", "track": "drums", "key": 40}) == ("missing_field", "tone", 1)
    assert failure({**remove, "track": "melody"})[0] == "out_of_range"


def test_notes_are_updated_moved_and_removed():
    result = apply(
        {"op": "update_notes", "notes": [{"id": "n1", "length": 240}, {"id": "n2", "velocity": 1}]},
        {"op": "move_notes", "track": "melody", "from": 0, "to": 480, "ticks": 10, "semitones": -12},
        {"op": "move_notes", "ids": ["n2", "n2"], "ticks": -100},
    )
    assert notes(result) == [("n1", 10, 240, 60, 100), ("n2", 380, 240, 76, 1)]
    result = apply({"op": "remove_notes", "ids": ["n3", "n1"]})
    assert notes(result, 1) == []
    assert {item["track"]: item["notes"] for item in result.removed} == {
        "melody": ["n1"],
        "drums": ["n3"],
    }


def test_copy_to_another_track_with_transpose():
    track = {"id": "second", "tone": "lead"}
    result = apply(
        {"op": "add_track", "track": track},
        {"op": "copy_notes", "track": "melody", "from": 0, "to": 480, "at": 100,
         "to_track": "second", "semitones": 12},
    )
    assert notes(result, 2) == [("n10", 100, 480, 84, 100)]
    assert len(notes(result)) == 2


def test_unused_tones_can_be_removed():
    assert failure({"op": "remove_tone", "id": "kick"}) == ("tone_in_use", "id", 1)
    result = apply({"op": "remove_track", "id": "drums"}, {"op": "remove_tone", "id": "kick"})
    assert [tone["id"] for tone in result.song["tones"]] == ["lead"]


def test_intermediate_overlaps_are_allowed():
    result = apply(
        {"op": "move_notes", "ids": ["n2"], "ticks": -480, "semitones": -4},
        {"op": "move_notes", "ids": ["n1"], "ticks": 480},
    )
    assert [item[:2] for item in notes(result)] == [("n2", 0), ("n1", 480)]


def test_overlap_reports_operation_and_input_order():
    with pytest.raises(ContentError) as caught:
        apply(
            {"op": "set", "path": "volume", "value": 1},
            {"op": "add_notes", "track": "melody",
             "notes": [{"start": "1:2:10", "length": 10, "pitch": "E5"}]},
        )
    details = caught.value.issues[0].details
    assert details == {"path": "melody", "value": ["n2", "notes.1"], "operation": 2}


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        ({}, ("unknown_field", "op", 1)),
        (1, ("invalid_type", "", 1)),
        ({"op": []}, ("unknown_field", "op", 1)),
        ({"op": "set", "path": "volume"}, ("missing_field", "value", 1)),
        ({"op": "set", "path": 1, "value": 1}, ("invalid_type", "", 1)),
        ({"op": "set", "path": "volume", "value": 2}, ("out_of_range", "volume", 1)),
        ({"op": "set", "path": "melodi.pan", "value": 0}, ("unknown_reference", "melodi.pan", 1)),
        ({"op": "set", "path": "melody.keys", "value": []}, ("unknown_field", "melody.keys", 1)),
        ({"op": "set", "path": "melody.tone", "value": "x"}, ("unknown_reference", "melody.tone", 1)),
        ({"op": "set", "path": "n1.start", "value": "1:5"}, ("out_of_range", "n1.start", 1)),
        ({"op": "set", "path": "n1.length", "value": "1:2"}, ("invalid_type", "n1.length", 1)),
        ({"op": "set", "path": "loop_start", "value": 9999}, ("out_of_range", "loop_start", 1)),
        ({"op": "unset", "path": "melody.tone"}, ("out_of_range", "melody.tone", 1)),
        ({"op": "add_track", "track": {"id": "melody", "tone": "lead"}}, ("duplicate_id", "track.id", 1)),
        ({"op": "add_track", "track": {"tone": "lead"}}, ("missing_field", "track.id", 1)),
        ({"op": "add_track", "track": {"id": "a", "tone": "lead"}, "index": 4}, ("out_of_range", "index", 1)),
        ({"op": "remove_track", "id": []}, ("unknown_reference", "id", 1)),
        ({"op": "add_notes", "track": "melody", "notes": []}, ("out_of_range", "notes", 1)),
        (
            {"op": "add_notes", "track": "melody", "notes": [note(9, 0, 1, 60)]},
            ("unknown_field", "notes.1.id", 1),
        ),
        (
            {"op": "add_notes", "track": "drums", "notes": [{"start": 0, "length": 1, "pitch": 40}]},
            ("unassigned_key", "notes.1.pitch", 1),
        ),
        ({"op": "update_notes", "notes": [{"id": "n99", "pitch": 1}]}, ("unknown_reference", "notes.1.id", 1)),
        ({"op": "update_notes", "notes": [{"id": "n1"}]}, ("missing_field", "notes.1", 1)),
        ({"op": "move_notes", "ids": ["n1"]}, ("missing_field", "ticks", 1)),
        ({"op": "move_notes", "ids": ["n1"], "ticks": -1}, ("out_of_range", "n1.start", 1)),
        ({"op": "move_notes", "ids": ["n1"], "semitones": 48}, ("out_of_range", "n1.pitch", 1)),
        ({"op": "move_notes", "ids": ["n1"], "track": "melody", "ticks": 1}, ("missing_field", "ids", 1)),
        ({"op": "remove_notes", "ids": ["n99"]}, ("unknown_reference", "ids", 1)),
        ({"op": "remove_notes", "track": "melody", "from": 900, "to": 999}, ("unknown_reference", "from", 1)),
        ({"op": "remove_notes", "track": "melody", "from": 9, "to": 9}, ("out_of_range", "from", 1)),
        (
            {"op": "copy_notes", "track": "melody", "from": 0, "to": 1, "at": 0, "times": 99_999},
            ("out_of_range", "times", 1),
        ),
        ({"op": "remove_tone", "id": "x"}, ("unknown_reference", "id", 1)),
    ],
)
def test_invalid_operations(operation, expected):
    assert failure(operation) == expected


@pytest.mark.parametrize("operations", [None, {}, []])
def test_operations_must_be_a_list(operations):
    with pytest.raises(ContentError):
        apply_operations(song(), operations)


def test_mono_switch_reports_remaining_overlaps():
    raw = raw_song()
    raw["tracks"][0]["notes"].append(note(4, 0, 480, 60))
    result = failure({"op": "set", "path": "melody.mode", "value": "mono"}, source=validate(raw))
    assert result == ("note_overlap", "melody", 1)


def test_replace_notes():
    before = song()["tracks"][0]
    old = [note["id"] for note in before["notes"]]
    # 前の音符と重なっていてもよい
    new = [{"start": 0, "length": 480, "pitch": "D5"}, {"start": 480, "length": 240, "pitch": "F5"}]
    result = apply({"op": "replace_notes", "track": "melody", "notes": new})
    track = result.song["tracks"][0]
    assert [(note["start"], note["pitch"]) for note in track["notes"]] == [(0, 74), (480, 77)]
    assert {**track, "notes": []} == {**before, "notes": []}
    assert result.song["tracks"][1] == song()["tracks"][1]
    assert result.removed == [{"operation": 1, "track": "melody", "notes": old}]
    identifiers = [note["id"] for note in track["notes"]]
    assert result.added[0]["notes"] == identifiers and not set(identifiers) & set(old)
    emptied = apply({"op": "replace_notes", "track": "melody", "notes": []})
    assert emptied.song["tracks"][0]["notes"] == []
    wrong = [{"start": 0, "length": 1, "pitch": 999}]
    with pytest.raises(ContentError) as caught:
        apply({"op": "replace_notes", "track": "melody", "notes": wrong})
    assert caught.value.issues[0].details["path"] == "notes.1.pitch"


def test_replacing_notes_counts_only_the_new_ones(monkeypatch):
    """上限の近くでも、前の音符の分は数えずに置き換えられる。"""
    count = sum(len(track["notes"]) for track in song()["tracks"])
    monkeypatch.setattr("retro_music_master.song.operations.MAXIMUM_NOTES", count)
    kept = len(song()["tracks"][0]["notes"])
    new = [{"start": 480 * n, "length": 240, "pitch": 60} for n in range(kept)]
    result = apply({"op": "replace_notes", "track": "melody", "notes": new})
    assert len(result.song["tracks"][0]["notes"]) == kept
