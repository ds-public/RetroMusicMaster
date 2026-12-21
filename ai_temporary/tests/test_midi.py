"""MIDI の書き出しを、別のライブラリ mido でも読んで確かめる。"""

import io
import random

import mido
import pytest
from helpers import TONES, note, raw_song, tone_entry

from retro_music_master.issues import ContentError
from retro_music_master.output.midi import create_midi, read_midi
from retro_music_master.song.curve import value_at
from retro_music_master.song.document import song_end, validate
from retro_music_master.song.folder import import_tone


def build(tracks, **items):
    tones = [tone_entry(name) for name in ("lead", "noise")]
    number = 0
    for track in tracks:
        for item in track["notes"]:
            number += 1
            item["id"] = f"n{number}"
    return validate(raw_song(tones=tones, tracks=tracks, next_note=number + 1, **items))


def tone_track(identifier, *notes, **items):
    return {"id": identifier, "tone": "lead", "notes": [note(1, *values) for values in notes], **items}


def drum_track(identifier, *notes, keys=(36,), **items):
    keys = [key if isinstance(key, dict) else {"key": key, "tone": "noise"} for key in keys]
    return {"id": identifier, "type": "drum", "keys": keys, "notes": [note(1, *v) for v in notes], **items}


def load(song, tracks=None):
    """mido で読み、トラックごとの (tick, メッセージ) の並びを返す。"""
    content = create_midi(song, {}, tracks).content
    file = mido.MidiFile(file=io.BytesIO(content), charset="utf-8")
    assert (file.type, file.ticks_per_beat) == (1, 480)
    result = []
    for track in file.tracks:
        tick, items = 0, []
        for message in track:
            tick += message.time
            items.append((tick, message))
        assert items[-1][1].type == "end_of_track" and tick == song_end(song)
        result.append(items)
    return result


def notes_of(items):
    sounding, notes = {}, []
    for tick, message in items:
        if message.type == "note_on":
            assert message.note not in sounding
            sounding[message.note] = (tick, message.velocity)
        elif message.type == "note_off":
            start, velocity = sounding.pop(message.note)
            notes.append((start, tick - start, message.note, velocity))
    assert not sounding
    return sorted(notes)


def controls(items, number):
    return [
        (tick, message.value)
        for tick, message in items
        if message.type == "control_change" and message.control == number
    ]


def test_notes_names_tempos_and_meters():
    generator = random.Random(2)
    notes = [
        (start, generator.randrange(1, 121), generator.randrange(24, 120), generator.randrange(1, 128))
        for start in range(0, 9600, 120)
    ]
    song = build(
        [tone_track("m", *notes, name="主旋律", midi_program=12), drum_track("d", (0, 60, 36))],
        name="草原の道",
        tempos=[{"start": 0, "bpm": 120}, {"start": 500, "bpm": 150}, {"start": 99999, "bpm": 60}],
        meters=[{"start": 0, "beats": 4, "unit": 4}, {"start": 1920, "beats": 7, "unit": 8}],
    )
    head, melody, drums = load(song)
    assert notes_of(melody) == sorted(notes)
    assert notes_of(drums) == [(0, 60, 36, 100)]
    assert [items[0][1].name for items in (head, melody, drums)] == ["草原の道", "主旋律", "d"]
    tempos = [(tick, m.tempo) for tick, m in head if m.type == "set_tempo"]
    assert tempos == [(0, 500000), (500, 400000)]
    meters = [(t, m.numerator, m.denominator) for t, m in head if m.type == "time_signature"]
    assert meters == [(0, 4, 4), (1920, 7, 8)]
    assert {m.channel for _, m in melody if not m.is_meta} == {0}
    assert {m.channel for _, m in drums if not m.is_meta} == {9}
    assert [m.program for _, m in melody if m.type == "program_change"] == [11]
    assert not any(m.type == "marker" for _, m in head)


def test_same_pitch_in_succession():
    items = load(build([tone_track("m", (0, 480, 60), (480, 480, 60))]))[1]
    assert notes_of(items) == [(0, 480, 60, 100), (480, 480, 60, 100)]


def test_volume_pan_and_curves():
    pitch = [[0, -12, "linear"], [100, 12, "step"], [300, 1, "linear"]]
    volume = [[100, 1, "linear"], [200, 0.5, "step"], [400, 0.25, "linear"]]
    track = tone_track("m", (0, 960, 60), volume=0.5, pan=-1, pitch_curve=pitch, volume_curve=volume)
    items = load(build([track]))[1]
    assert (controls(items, 7), controls(items, 10)) == ([(0, 64)], [(0, 1)])
    assert [controls(items, number)[0][1] for number in (101, 100, 6, 38)] == [0, 0, 12, 0]
    bends = [(tick, m.pitch) for tick, m in items if m.type == "pitchwheel"]
    assert bends[0] == (0, -8192)
    assert bends[1:10] == [(n * 10, round(-8192 + 1638.4 * n)) for n in range(1, 10)]
    assert bends[10:] == [(100, 8191), (300, 683)]
    levels = controls(items, 11)
    assert (levels[0], levels[-2], levels[-1]) == ((0, 127), (200, 64), (400, 32))
    for tick, value in levels:
        assert abs(value - 127 * value_at(volume, tick, 1)) <= 0.5
    plain = load(build([tone_track("m", (0, 960, 60))]))[1]
    assert not any(m.type == "pitchwheel" for _, m in plain) and not controls(plain, 11)


def test_loop_restores_settings():
    track = tone_track("m", (0, 960, 60), (1920, 960, 60), volume=0.8, volume_curve=[[0, 1]],
                       pitch_curve=[[0, 0], [2880, 2]])  # fmt: skip
    tempos = [{"start": 0, "bpm": 120}, {"start": 2880, "bpm": 60}]
    head, items = load(build([track], loop_start=1920, tempos=tempos))
    assert [(t, m.text) for t, m in head if m.type == "marker"] == [(1920, "loopStart"), (3840, "loopEnd")]
    assert controls(head, 111) == [(1920, 0)]
    assert [t for t, m in head if m.type == "set_tempo"] == [0, 1920, 2880]
    assert [t for t, m in head if m.type == "time_signature"] == [0, 1920]
    assert [t for t, _ in controls(items, 7)] == [0, 1920]
    assert [t for t, _ in controls(items, 10)] == [0, 1920]
    assert [t for t, _ in controls(items, 11)] == [0, 1920]
    assert 1920 in [t for t, m in items if m.type == "pitchwheel"]
    kinds = [m.type for t, m in items if t == 1920]
    assert kinds == ["control_change"] * 3 + ["pitchwheel", "note_on"]
    # 小節の途中から戻る曲では、拍子を書き直さない
    head = load(build([track], loop_start=480))[0]
    assert [t for t, m in head if m.type == "time_signature"] == [0]


def test_drum_velocity_includes_volumes():
    keys = [{"key": 36, "tone": "noise", "volume": 0.5}, {"key": 38, "tone": "noise", "volume": 0}]
    track = drum_track("d", (0, 60, 36), (0, 60, 38), (960, 60, 36), (1440, 60, 36, 1), keys=keys,
                       volume=0.8, volume_curve=[[0, 1, "step"], [480, 0.5]])  # fmt: skip
    assert notes_of(load(build([track]))[1]) == [(0, 60, 36, 40), (960, 60, 36, 20), (1440, 60, 36, 1)]


def test_channels():
    tracks = [tone_track(f"t{n}", (0, 480, 60)) for n in range(15)]
    tracks.insert(3, drum_track("d", (0, 60, 36)))
    midi = create_midi(build(tracks), {})
    assert [t.channel for t in midi.tracks if t.program] == [*range(1, 10), *range(11, 17)]
    tracks = [tone_track(f"t{n}", (0, 480, 60)) for n in range(16)]
    song = build(tracks)
    with pytest.raises(ContentError) as caught:
        create_midi(song, {})
    assert caught.value.issues[0].code == "too_many_channels"
    assert [t.channel for t in create_midi(song, {}, {"t3", "t15"}).tracks] == [1, 2]


def test_drum_tracks_cannot_overlap():
    tracks = [drum_track("a", (0, 120, 36)), drum_track("b", (60, 120, 36))]
    with pytest.raises(ContentError) as caught:
        create_midi(build(tracks), {})
    assert caught.value.issues[0].code == "midi_key_overlap"
    assert len(create_midi(build(tracks), {}, {"a"}).tracks) == 1
    tracks = [drum_track("a", (0, 120, 36)), drum_track("b", (60, 120, 38), keys=[38])]
    assert len(create_midi(build(tracks), {}).tracks) == 2


def test_warnings():
    tones = {name: import_tone(name, TONES / f"{name}.rtone.json") for name in ("lead", "noise")}

    def codes(*tracks):
        return [issue.code for issue in create_midi(build(list(tracks)), tones).warnings]

    base = ["tone_not_included"]
    assert codes(tone_track("m", (0, 480, 60)), drum_track("d", (0, 60, 36))) == base
    assert codes({**tone_track("m", (0, 480, 60)), "tone": "noise"}) == [*base, "unpitched_as_notes"]
    changing = [[0, 1], [30, 0.5]]
    steady = [[0, 1, "step"], [60, 0.5]]
    assert codes(drum_track("d", (0, 60, 36), volume_curve=steady)) == base
    for lost in (
        {"pan": 0.5},
        {"volume": 0},
        {"volume_curve": changing},
        {"keys": [{"key": 36, "tone": "noise", "pitch": 60}]},
    ):
        assert codes(drum_track("d", (0, 60, 36), **lost)) == [*base, "drum_approximated"]
    assert codes(drum_track("d", (0, 60, 34), keys=[34])) == [*base, "nonstandard_drum_key"]


def test_reader_rejects_damage():
    content = create_midi(build([tone_track("m", (0, 480, 60))]), {}).content
    assert read_midi(content)[0][1][0].length == 480
    for damaged in (content[:-1], content + b"x", b"x" + content[1:]):
        with pytest.raises(ValueError):
            read_midi(damaged)


def test_command(run, tmp_path):
    from test_references import SONG

    code, document = run("export-midi", str(SONG), "--output", "曲 1")
    result = document["result"]
    assert (code, result["file"], result["saved"], result["loop"]) == (0, "曲 1.mid", True, True)
    assert len(mido.MidiFile(tmp_path / "曲 1.mid").tracks) == len(result["tracks"]) + 1
    assert run("export-midi", str(SONG), "--output", "曲 1.mid")[0] == 3
    track = ("--track", "t_lead", "--force", "--dry-run")
    _, document = run("export-midi", str(SONG), "--output", "曲 1.mid", *track)
    assert [item["id"] for item in document["result"]["tracks"]] == ["t_lead"]
    assert run("export-midi", str(SONG), "--output", "a.wav")[0] == 2
    assert [path.name for path in tmp_path.iterdir()] == ["曲 1.mid"]
