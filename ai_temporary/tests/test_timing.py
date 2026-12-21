"""時間と音名の換算を確かめる。"""

import pytest

from retro_music_master.song.pitch import note_name, note_number
from retro_music_master.song.timing import Meters, PositionRangeError, Tempos, bar_length


def meters(*changes):
    return Meters([dict(zip(("start", "beats", "unit"), item, strict=True)) for item in changes])


def test_note_names_round_trip():
    names = [note_name(number) for number in range(24, 120)]
    assert (names[0], names[36], names[45], names[-1]) == ("C1", "C4", "A4", "B8")
    assert [note_number(name) for name in names] == list(range(24, 120))
    assert (note_number("Bb3"), note_number("F#4"), note_number("Cb4")) == (58, 66, 59)


@pytest.mark.parametrize("name", ["", "H4", "c4", "C", "C##4", "4", "C４"])
def test_invalid_note_names(name):
    with pytest.raises(ValueError):
        note_number(name)


def test_bar_lengths():
    lengths = [bar_length({"beats": b, "unit": u}) for b, u in ((4, 4), (3, 4), (7, 8), (6, 8))]
    assert lengths == [1920, 1440, 1680, 1440]


def test_positions_follow_meter_changes():
    table = meters((0, 4, 4), (3840, 6, 8), (6720, 3, 4))
    examples = {"1:1": 0, "1:2:240": 720, "2:4": 3360, "3:1": 3840, "3:6:239": 5279, "5:2": 7200}
    for text, tick in examples.items():
        assert table.parse(text) == tick
        assert table.text(tick) == text
    assert table.bar_end(3840) == 3840
    assert table.bar_end(3841) == 5280


@pytest.mark.parametrize("text", ["0:1", "1:0", "1:5", "1:1:480", "3:7", "3:1:240"])
def test_positions_outside_meter(text):
    with pytest.raises(PositionRangeError):
        meters((0, 4, 4), (3840, 6, 8)).parse(text)


@pytest.mark.parametrize("text", ["", "1", "1:", "a:b", "-1:1", "1:1:1:1", "1.5:1"])
def test_unreadable_positions(text):
    with pytest.raises(ValueError):
        meters((0, 4, 4)).parse(text)


def test_seconds_follow_tempo_changes():
    tempos = Tempos([{"start": 0, "bpm": 120}, {"start": 960, "bpm": 60}])
    assert [tempos.seconds(tick) for tick in (0, 480, 960, 1440)] == [0, 0.5, 1, 2]
