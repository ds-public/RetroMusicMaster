"""render コマンドと WAV ファイルを確かめる。"""

import json
import struct
import wave
from pathlib import Path

import pytest
from helpers import TONES, note, raw_song

from retro_music_master import storage
from retro_music_master.json_text import format_json
from retro_music_master.output.audio import Loop, read_wav_loop
from retro_music_master.song.document import validate
from retro_music_master.song.folder import create_song, import_tone

SONG = "stage1/stage1.rmm.json"


@pytest.fixture
def stage(run):
    """旋律とドラムがある、2小節の曲を作る。"""
    tones = tuple(import_tone(name, TONES / f"{name}.rtone.json") for name in ("lead", "noise"))
    raw = raw_song(tones=[tone.entry for tone in tones], length=3840)
    raw["tracks"][1]["keys"][0]["tone"] = "noise"
    create_song(Path(SONG), validate(raw), tones, dry_run=False)
    return run


def set_value(run, **values):
    document = json.loads(Path(SONG).read_bytes())
    Path(SONG).write_bytes(format_json({**document, **values}).encode())


def error(result):
    return result[0], result[1]["errors"][0]["code"]


def test_wav_without_loop(stage):
    code, document = stage("render", SONG, "--output", "曲 1")
    assert code == 0
    result = document["result"]
    assert (result["file"], result["duration"], result["loop"]) == ("曲 1.wav", 4.0, None)
    assert result["peak_db"] < 0 and result["clipping"] is False and result["safe_volume"] is None
    with wave.open("曲 1.wav") as file:
        assert file.getparams()[:4] == (2, 2, 44100, 4 * 44100)
        assert any(file.readframes(1000))
    assert read_wav_loop(Path("曲 1.wav")) is None


def test_wav_with_loop(stage):
    set_value(stage, loop_start=1920)
    result = stage("render", SONG, "--output", "a.wav", "--rate", "48000")[1]["result"]
    loop = result["loop"]
    assert (loop["length"], loop["length_seconds"]) == (96000, 2.0)
    assert read_wav_loop(Path("a.wav")) == Loop(loop["start"], loop["length"])
    content = Path("a.wav").read_bytes()
    assert struct.unpack("<I", content[4:8])[0] == len(content) - 8
    frames = round(result["duration"] * 48000)
    assert len(content) == 44 + frames * 4 + 68
    preview = stage("render", SONG, "--output", "b.wav", "--loops", "2", "--fade", "1")[1]["result"]
    assert (preview["duration"], preview["loop"]) == (2 + 2 * 2 + 1, None)


def test_existing_files_are_protected(stage, monkeypatch):
    Path("a.wav").write_bytes(b"old")
    assert error(stage("render", SONG, "--output", "a.wav")) == (3, "file_exists")
    assert error(stage("render", SONG, "--output", "a.wav", "--dry-run")) == (3, "file_exists")
    assert error(stage("render", SONG, "--output", "none/a.wav")) == (3, "write_failed")

    def fail(*_):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as context:
        context.setattr(storage.os, "fsync", fail)
        assert error(stage("render", SONG, "--output", "a.wav", "--force")) == (3, "write_failed")
    assert Path("a.wav").read_bytes() == b"old"
    assert stage("render", SONG, "--output", "b.wav", "--dry-run")[1]["result"]["peak_db"] < 0
    assert sorted(path.name for path in Path().iterdir()) == ["a.wav", "stage1"]
    assert stage("render", SONG, "--output", "a.wav", "--force")[0] == 0
    assert len(Path("a.wav").read_bytes()) > 1000


@pytest.mark.parametrize(
    "options",
    [
        ("--output", "a.mp3"),
        ("--output", "a.wav", "--quality", "6"),
        ("--output", "a.ogg", "--quality", "11"),
        ("--output", "a.wav", "--rate", "8000"),
        ("--output", "a.wav", "--fade", "1"),
        ("--output", "a.wav", "--loops", "0"),
        ("--output", "a.wav", "--loops", "11"),
        ("--output", "a.wav", "--loops", "1", "--fade", "31"),
        ("--output", "a.wav", "--loops", "1", "--fade", "nan"),
        (),
    ],
)
def test_invalid_arguments(stage, options):
    assert error(stage("render", SONG, *options)) == (2, "invalid_argument")


def test_preview_needs_a_loop(stage):
    assert error(stage("render", SONG, "--output", "a.wav", "--loops", "2")) == (1, "out_of_range")


def test_preview_length_is_limited(stage):
    set_value(stage, loop_start=0, length=960 * 60 * 19)
    result = stage("render", SONG, "--output", "a.wav", "--loops", "4")
    assert error(result) == (1, "out_of_range")


def test_damaged_tone_stops_only_tracks_using_it(stage):
    next(Path("stage1/tones").glob("noise-*")).unlink()
    assert error(stage("render", SONG, "--output", "a.wav")) == (1, "invalid_tone")
    code, document = stage("render", SONG, "--output", "a.wav", "--track", "melody")
    assert code == 0
    assert [item["code"] for item in document["warnings"]] == ["tone_unavailable"]
    assert error(stage("render", SONG, "--output", "b.wav", "--track", "x")) == (1, "unknown_reference")


def test_clipping_is_reported(stage):
    set_value(stage, volume=1)
    notes = [note(n + 4, 0, 1920, 60 + n, 127) for n in range(4)]
    document = json.loads(Path(SONG).read_bytes())
    document["tracks"][0]["notes"] = notes
    Path(SONG).write_bytes(format_json(document).encode())
    code, document = stage("render", SONG, "--output", "a.wav")
    assert (code, document["result"]["clipping"]) == (0, True)
    assert document["warnings"][0]["allowed"] == [0, document["result"]["safe_volume"]]
