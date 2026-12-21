"""保存した基準曲と、合成結果が変わっていないかを比べる。"""

import wave
from pathlib import Path

import numpy as np

from retro_music_master.output.audio import read_wav_loop
from retro_music_master.song.folder import load_song, load_tones

REFERENCES = Path(__file__).resolve().parent / "references"
SONG = REFERENCES / "basic/basic.rmm.json"


def read(path):
    with wave.open(str(path)) as file:
        samples = np.frombuffer(file.readframes(file.getnframes()), "<i2")
        return file.getframerate(), samples.astype(int)


def test_reference_song_is_unchanged(run, tmp_path):
    code, document = run("render", str(SONG), "--output", "basic.wav", "--rate", "22050")
    assert (code, document["warnings"]) == (0, [])
    expected, actual = REFERENCES / "basic.wav", tmp_path / "basic.wav"
    assert read_wav_loop(actual) == read_wav_loop(expected)
    (rate, samples), (expected_rate, expected_samples) = read(actual), read(expected)
    assert (rate, samples.shape) == (expected_rate, expected_samples.shape)
    assert np.abs(samples - expected_samples).max() <= 1


def test_reference_song_covers_all_sources():
    tones, _ = load_tones(SONG, load_song(SONG))
    assert len({tone.document["tone"]["source"] for tone in tones.values()}) == 8
