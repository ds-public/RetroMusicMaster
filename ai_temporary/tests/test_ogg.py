"""Ogg の書き出しと、soundfile を使えない場合の案内。"""

import io
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile
from test_references import SONG
from test_render import SONG as STAGE
from test_render import set_value, stage  # noqa: F401

from retro_music_master.output import ogg, ogg_library


def encoded(seconds=1.0, quality=6):
    times = np.arange(round(44100 * seconds)) / 44100
    wave = np.sin(2 * np.pi * 440 * times)[:, None] * [0.5, 0.2]
    return ogg.encode(soundfile, [wave], 44100, quality)


@pytest.mark.parametrize("quality", [0, 6, 10])
def test_comments_do_not_change_the_sound(quality):
    content = encoded(quality=quality)
    assert ogg.read_loop(content) is None
    changed = ogg.write_loop(content, 123, 4567)
    assert ogg.read_loop(changed) == (123, 4567)
    # 書き直しても、以前の値は残らない
    changed = ogg.write_loop(changed, 8, 2**31)
    assert ogg.read_loop(changed) == (8, 2**31)
    assert changed.count(b"LOOPSTART=") == 1
    before, after = (soundfile.read(io.BytesIO(data))[0] for data in (content, changed))
    assert len(before) == 44100 and np.array_equal(before, after)


def test_page_checksums_match_the_library():
    """ライブラリが書いたページの検査値を、自前の計算でも再現できる。"""
    content = encoded()
    pages, packets, end = ogg._read_headers(content)
    numbers = [number for number, _ in pages[1:]]
    serial = int.from_bytes(content[14:18], "little")
    assert ogg._build_pages(packets, numbers, serial) == content[pages[0][1] : end]


def test_damaged_files_are_rejected():
    content = encoded()
    for damaged in (b"", content[:100], b"x" + content[1:]):
        with pytest.raises(ValueError):
            ogg.read_loop(damaged)


def test_render_ogg_matches_wav(run):
    _, document = run("render", str(SONG), "--output", "a.ogg")
    result = document["result"]
    run("render", str(SONG), "--output", "a.wav")
    sound, rate = soundfile.read("a.ogg")
    expected, _ = soundfile.read("a.wav")
    assert (rate, result["quality"], sound.shape) == (44100, 6, expected.shape)
    assert np.corrcoef(sound.ravel(), expected.ravel())[0, 1] > 0.98
    loop = result["loop"]
    assert ogg.read_loop(Path("a.ogg").read_bytes()) == (loop["start"], loop["length"])
    assert run("render", str(SONG), "--output", "a.ogg")[1]["errors"][0]["code"] == "file_exists"


def test_dry_run_and_preview(stage):  # noqa: F811
    set_value(stage, loop_start=1920)
    code, document = stage("render", STAGE, "--output", "a.ogg", "--dry-run", "--quality", "0")
    assert (code, document["result"]["quality"], Path("a.ogg").exists()) == (0, 0, False)
    result = stage("render", STAGE, "--output", "a.ogg", "--loops", "1")[1]["result"]
    assert result["loop"] is None and ogg.read_loop(Path("a.ogg").read_bytes()) is None


def test_clipping_after_compression_is_reported(stage, monkeypatch):  # noqa: F811
    inspect = ogg.inspect
    monkeypatch.setattr(ogg, "inspect", lambda *items: (*inspect(*items)[:3], 1.21))
    _, document = stage("render", STAGE, "--output", "a.ogg")
    assert (document["result"]["clipping"], document["result"]["safe_volume"]) == (True, 0.45)
    assert [warning["code"] for warning in document["warnings"]] == ["clipping"]


@pytest.mark.parametrize(
    ("library", "code"),
    [
        (None, "library_missing"),
        (SimpleNamespace(available_subtypes=lambda _: {}), "library_broken"),
        (SimpleNamespace(), "library_broken"),
    ],
)
def test_library_problems(stage, monkeypatch, library, code):  # noqa: F811
    def load(name):
        if library is None:
            raise ModuleNotFoundError(name=name)
        return library

    monkeypatch.setattr(ogg_library.importlib, "import_module", load)
    status, document = stage("render", STAGE, "--output", "a.ogg")
    error = document["errors"][0]
    assert (status, error["code"]) == (4, code)
    assert sys.executable in error["command"] and "soundfile" in error["command"]
    assert not Path("a.ogg").exists()
    assert stage("render", STAGE, "--output", "a.wav")[0] == 0
    assert stage("export-midi", STAGE, "--output", "a.mid")[0] == 0
