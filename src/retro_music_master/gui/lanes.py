"""変化の編集欄で選べる、強さと変化曲線の種類。"""

from dataclasses import dataclass

from retro_music_master.song.document import Track
from retro_music_master.song.expression import timbre_value
from retro_music_master.song.fields import TIMBRES, TRACK_FIELDS, Curve
from retro_music_master.song.folder import Tone

VELOCITY = "velocity"


@dataclass(frozen=True)
class Lane:
    """種類ごとの表示。decimals は、ドラッグで決める値の小数点以下の桁数とする。"""

    label: str
    low: float
    high: float
    step: float = 0.05
    decimals: int = 2
    unit: str = ""


def _curve(name: str, label: str, step: float = 0.05, decimals: int = 2, unit: str = "") -> Lane:
    """範囲を、曲データの定義から作る。"""
    field = TRACK_FIELDS["tone"][name]
    assert isinstance(field, Curve)
    return Lane(label, field.value.minimum, field.value.maximum, step, decimals, unit)


LANES = {
    VELOCITY: Lane("強さ", 0, 127),
    "pitch_curve": _curve("pitch_curve", "音程", 0.1, unit=" 半音"),
    "volume_curve": _curve("volume_curve", "音量"),
    "pan_curve": _curve("pan_curve", "定位"),
    "vibrato_curve": _curve("vibrato_curve", "ビブラート", unit=" 半音"),
    "duty_curve": _curve("duty_curve", "矩形波幅", 1, 1, " %"),
    "noise_rate_curve": _curve("noise_rate_curve", "ノイズ", 100, 0, " Hz"),
    "modulation_curve": _curve("modulation_curve", "変調"),
    "feedback_curve": _curve("feedback_curve", "フィードバック"),
    "brightness_curve": _curve("brightness_curve", "明るさ"),
}


def usable(track: Track, tone: Tone | None, name: str) -> bool:
    """曲線が、トラックの音色で音に反映されるかを返す。"""
    if name in TIMBRES:
        return timbre_value(tone, name) is not None
    unpitched = tone is not None and tone.document["pitch_mode"] == "unpitched"
    return name != "vibrato_curve" or not unpitched


def offered(track: Track | None, tone: Tone | None) -> list[str]:
    """選択肢に出す種類を返す。使えない曲線は、点が残っている場合だけ含める。"""
    if track is None:
        return [VELOCITY]
    return [
        name
        for name in LANES
        if name == VELOCITY or (name in track and (track[name] or usable(track, tone, name)))
    ]


def neutral(track: Track | None, tone: Tone | None, name: str) -> float | None:
    """点がないときの値を返す。音色の曲線では、音色の値とする。"""
    if name in TIMBRES:
        return timbre_value(tone, name)
    field = TRACK_FIELDS["tone"].get(name)
    return field.neutral if isinstance(field, Curve) else None
