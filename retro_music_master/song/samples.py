"""preset_tones/Standard に置いた標準の音色と、それを使う最初の曲。"""

from pathlib import Path

from retro_music_master.issues import IssueError
from retro_music_master.song.document import Song, new_song
from retro_music_master.song.folder import Tone, import_tone
from retro_music_master.song.operations import apply_operations
from retro_music_master.song.presets import PRESET_FOLDER
from retro_music_master.song.tone import TONE_EXTENSION

# ドラムのトラックを加えたときの、鍵の割り当て
DRUM_KEYS = (
    {"key": 36, "tone": "kick", "pitch": 33, "volume": 1},
    {"key": 38, "tone": "snare", "pitch": 55, "volume": 0.75},
    {"key": 42, "tone": "hat", "pitch": 69, "volume": 0.5},
    {"key": 46, "tone": "open_hat", "pitch": 69, "volume": 0.5},
)


def sample_path(name: str) -> Path:
    return PRESET_FOLDER / "Standard" / f"{name}{TONE_EXTENSION}"


def load_samples(names: list[str]) -> list[Tone]:
    """標準の音色を読む。1 つでも読めなければ、何も使わず空の並びを返す。"""
    try:
        return [import_tone(name, sample_path(name)) for name in names]
    except IssueError:
        return []


def starter_song(name: str) -> tuple[Song, dict[str, Tone]]:
    """すぐに音符を置けるよう、音色とトラックを 1 つずつ入れた曲を返す。"""
    song, tones = new_song(name), {tone.entry["id"]: tone for tone in load_samples(["lead"])}
    if tones:
        song = {**song, "tones": [tone.entry for tone in tones.values()]}
        track = {"id": "track1", "type": "tone", "name": "トラック 1", "tone": "lead"}
        song = apply_operations(song, [{"op": "add_track", "track": track}], tones).song
    return song, tones
