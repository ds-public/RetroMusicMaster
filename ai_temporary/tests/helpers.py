"""試験で共通に使う曲の作成。"""

import copy
from pathlib import Path

from retro_music_master.song.document import validate

TONES = Path(__file__).resolve().parent / "tones"
SOURCES = {
    "lead": "psg",
    "noise": "psg",
    "chime": "opl2",
    "crystal": "opl3",
    "bass": "opn",
    "bell": "dx7",
    "wave": "wavetable",
    "organ": "additive",
    "pluck": "pcm",
    "sample": "pcm",
}


def tone_entry(identifier, digest="0" * 64):
    return {"id": identifier, "file": f"{identifier}-{digest[:8]}.rtone.json", "sha256": digest}


def note(number, start, length, pitch, velocity=100):
    values = (f"n{number}", start, length, pitch, velocity)
    return dict(zip(("id", "start", "length", "pitch", "velocity"), values, strict=True))


def raw_song(**items):
    """通常トラックとドラムトラックが1つずつある曲を返す。"""
    return copy.deepcopy(
        {
            "format": "retro_music_master",
            "version": 1,
            "revision": 1,
            "next_note": 10,
            "name": "試験",
            "tones": [tone_entry("lead"), tone_entry("kick")],
            "tracks": [
                {
                    "id": "melody",
                    "tone": "lead",
                    "notes": [note(1, 0, 480, 72), note(2, 480, 240, 76)],
                },
                {
                    "id": "drums",
                    "type": "drum",
                    "keys": [{"key": 36, "tone": "kick"}],
                    "notes": [note(3, 0, 120, 36)],
                },
            ],
            **items,
        }
    )


def song(**items):
    return validate(raw_song(**items))
