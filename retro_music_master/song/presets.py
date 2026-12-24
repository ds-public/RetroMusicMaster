"""preset_tones に置いたプリセット音色の索引。"""

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from retro_music_master.issues import IssueError
from retro_music_master.json_text import parse
from retro_music_master.song.tone import TONE_EXTENSION, parse_tone, tone_name
from retro_music_master.storage import read_bytes

PRESET_FOLDER = Path(__file__).resolve().parents[2] / "preset_tones"
PRESET_INDEX = PRESET_FOLDER / "preset_tones.json"
# 音色を分けて置くフォルダと、その説明
PRESET_GROUPS = {
    "Standard": "曲作りに最低限必要な、主旋律、伴奏、低音、ドラムの音色",
    "PSG": "家庭用ゲーム機風の矩形波、三角波、ノイズ",
    "FM": "楽器に見立てた FM 音源の音色。番号は General MIDI の音色番号",
    "PCM": "16 ビット機風の PCM 音源の音色。番号は General MIDI の音色番号で、129 からはドラム",
}


@dataclass(frozen=True)
class Preset:
    number: int
    label: str
    description: str
    path: Path

    @property
    def name(self) -> str:
        """登録するときの音色 ID の候補。"""
        return tone_name(self.path)

    @property
    def title(self) -> str:
        return f"{self.number:03d} {self.label}"


def load_presets(group: str) -> list[Preset]:
    """フォルダに属する音色を番号順に返す。索引を読めなければ、空の並びを返す。"""
    try:
        presets = [
            Preset(
                int(item["number"]),
                str(item["label"]),
                str(item["description"]),
                PRESET_FOLDER / item["file"],
            )
            for item in parse(read_bytes(PRESET_INDEX))["tones"]
            if item["file"].startswith(f"{group}/")
        ]
    except (IssueError, KeyError, TypeError, ValueError, AttributeError):
        return []
    return sorted(presets, key=lambda preset: preset.number)


def display_name(document: dict[str, Any]) -> str:
    """音色 JSON の内容から、表示名を返す。"""
    if document["version"] == 1:
        # 版 1 のプリセット音色の name は、ファイル名と同じだった
        preset = _preset_files().get(document["name"])
        current = _read(preset) if preset else None
        if current and current["tone"] == document["tone"]:
            return current["name"]
    return document["name"]


@cache
def _preset_files() -> dict[str, Path]:
    return {
        preset.path.name.removesuffix(TONE_EXTENSION): preset.path
        for group in PRESET_GROUPS
        for preset in load_presets(group)
    }


@cache
def _read(path: Path) -> dict[str, Any] | None:
    try:
        return parse_tone(read_bytes(path))
    except IssueError:
        return None
