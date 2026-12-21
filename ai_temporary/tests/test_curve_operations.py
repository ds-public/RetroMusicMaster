"""変化曲線の部分編集と、強さの一括変更。"""

import random

import pytest
from helpers import note, song

from retro_music_master.issues import ContentError
from retro_music_master.song.curve import value_at
from retro_music_master.song.operations import apply_operations

LENGTH = 1920


def edited(source, *operations):
    return apply_operations(source, list(operations)).song["tracks"][0]


def with_curves(**curves):
    source = song(length=LENGTH)
    source["tracks"][0].update(curves)
    return source


def values(curve, neutral=0):
    return [value_at(curve, tick, neutral) for tick in range(LENGTH)]


def random_curve(generator, low, high):
    ticks = sorted(generator.sample(range(LENGTH), generator.randrange(6)))
    return [
        [tick, round(generator.uniform(low, high), 4), generator.choice(("linear", "step"))]
        for tick in ticks
    ]


def test_outside_is_unchanged_and_inside_is_relative():
    generator = random.Random(1)
    for _ in range(150):
        curve = random_curve(generator, -5, 5)
        source = with_curves(pitch_curve=curve)
        start, end = sorted(generator.sample(range(LENGTH + 1), 2))
        place = {"track": "melody", "from": start, "to": end}
        before = values(curve)
        slide = edited(source, {"op": "add_slide", **place, "from_semitones": -3})
        after = values(slide["pitch_curve"])
        for tick in range(LENGTH):
            offset = -3 * (end - tick) / (end - start) if start <= tick < end else 0
            assert after[tick] == pytest.approx(before[tick] + offset, abs=3e-4), (curve, start, end)
        if end - start >= 100:
            shaken = edited(source, {"op": "add_vibrato", **place, "depth": 1, "period": 100})
            offsets = [a - b for a, b in zip(values(shaken["pitch_curve"]), before, strict=True)]
            assert offsets[:start] == pytest.approx([0] * start, abs=3e-4)
            assert offsets[end:] == pytest.approx([0] * (LENGTH - end), abs=3e-4)
            assert offsets[start] == pytest.approx(0, abs=3e-4)
            assert max(offsets) == pytest.approx(1, abs=3e-4)
            assert min(offsets) >= -1.0003
        points = [[start, 2], [end - 1, 3]] if end - start > 1 else [[start, 2]]
        replace = {"op": "edit_curve", "path": "melody.pitch_curve", "from": start, "to": end}
        for new in (points, []):
            after = values(edited(source, {**replace, "points": new})["pitch_curve"])
            assert after[:start] == pytest.approx(before[:start], abs=3e-4)
            assert after[end:] == pytest.approx(before[end:], abs=3e-4)
            if new:
                assert (after[start], after[end - 1]) == (2, points[-1][1])


def test_vibrato_shape():
    operation = {"op": "add_vibrato", "track": "melody", "from": 480, "to": 800}
    assert edited(song(), operation)["pitch_curve"] == [
        [479, 0, "step"], [480, 0, "linear"], [520, 0.3, "linear"], [600, -0.3, "linear"],
        [680, 0.3, "linear"], [760, -0.3, "linear"], [800, 0, "linear"],
    ]  # fmt: skip


def test_slide_down_returns_at_once():
    operation = {"op": "add_slide", "track": "melody", "from": 0, "to": 240, "to_semitones": -2}
    curve = edited(song(), operation)["pitch_curve"]
    assert curve == [[0, 0, "linear"], [239, -2, "linear"], [240, 0, "linear"]]


def test_edit_curve_holds_ends_inside_the_range():
    place = {"op": "edit_curve", "path": "melody.volume_curve", "from": 480, "to": 960}
    track = edited(with_curves(), {**place, "points": [[600, 0.5]]})
    after = values(track["volume_curve"], 1)
    assert after[:480] == [1] * 480
    assert after[480:960] == [0.5] * 480
    assert after[960:] == [1] * 960


def test_value_is_kept_after_the_end_of_the_song():
    """フェードアウトの後の余韻が、元の音量に戻らない。"""
    place = {"op": "edit_curve", "path": "melody.volume_curve", "from": 960, "to": LENGTH}
    track = edited(with_curves(), {**place, "points": [[960, 1], [1900, 0]]})
    assert track["volume_curve"][-1] == [1900, 0, "step"]


def test_removing_points_restores_the_original():
    source = song(length=LENGTH)
    place = {"from": 480, "to": 960}
    track = edited(
        source,
        {"op": "add_vibrato", "track": "melody", **place},
        {"op": "edit_curve", "path": "melody.pitch_curve", **place, "points": []},
    )
    assert values(track["pitch_curve"]) == [0] * LENGTH


def test_set_velocity():
    source = song()
    source["tracks"][0]["notes"] = [note(1, 0, 480, 72, 100), note(2, 480, 240, 76, 25)]
    place = {"op": "set_velocity", "track": "melody", "from": 0, "to": 960}

    def strengths(**options):
        result = apply_operations(source, [{**place, **options}])
        found = [item["velocity"] for item in result.song["tracks"][0]["notes"]]
        return found, result.changed[0]["limited"]

    assert strengths(velocity=90) == ([90, 90], [])
    assert strengths(add=30) == ([127, 55], ["n1"])
    assert strengths(add=-30) == ([70, 1], ["n2"])
    assert strengths(scale=0.5) == ([50, 13], [])
    result = apply_operations(source, [{"op": "set_velocity", "ids": ["n2"], "velocity": 64}])
    assert result.changed == [
        {"operation": 1, "notes": ["n2"], "velocity_before": [25, 25], "velocity_after": [64, 64],
         "limited": []}
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        ({"op": "set_velocity", "ids": ["n1"]}, ("missing_field", "velocity")),
        ({"op": "set_velocity", "ids": ["n1"], "add": 1, "scale": 2}, ("missing_field", "velocity")),
        ({"op": "set_velocity", "ids": ["n1"], "velocity": 128}, ("out_of_range", "velocity")),
        ({"op": "add_vibrato", "track": "drums", "from": 0, "to": 480}, ("out_of_range", "track")),
        ({"op": "add_vibrato", "track": "melody", "from": 0, "to": 99}, ("out_of_range", "to")),
        ({"op": "add_vibrato", "track": "melody", "from": 0, "to": 480, "depth": 0},
         ("out_of_range", "depth")),
        ({"op": "add_vibrato", "track": "melody", "from": 0, "to": 3000000, "period": 8},
         ("out_of_range", "melody.pitch_curve")),
        ({"op": "add_slide", "track": "melody", "from": 0, "to": 480},
         ("missing_field", "from_semitones")),
        ({"op": "add_slide", "track": "melody", "from": 0, "to": 480, "to_semitones": 13},
         ("out_of_range", "melody.pitch_curve.2")),
        ({"op": "edit_curve", "path": "melody.volume", "from": 0, "to": 480, "points": []},
         ("invalid_type", "path")),
        ({"op": "edit_curve", "path": "drums.pitch_curve", "from": 0, "to": 480, "points": []},
         ("unknown_field", "drums.pitch_curve")),
        ({"op": "edit_curve", "path": "melody.volume_curve", "from": 0, "to": 480,
          "points": [[480, 1]]}, ("out_of_range", "points")),
        ({"op": "edit_curve", "path": "melody.volume_curve", "from": 0, "to": 480,
          "points": [[0, 2]]}, ("out_of_range", "points.1")),
    ],
)  # fmt: skip
def test_errors(operation, expected):
    with pytest.raises(ContentError) as caught:
        apply_operations(song(), [operation])
    issue = caught.value.issues[0]
    assert (issue.code, issue.details["path"], issue.details["operation"]) == (*expected, 1)
