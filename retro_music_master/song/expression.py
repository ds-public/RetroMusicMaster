"""音色と表現の組み合わせ。音色が対応しない表現は無視し、警告で知らせる。"""

from collections.abc import Collection, Mapping
from typing import Any

from retro_synth.fields import OVERRIDES, with_defaults

from retro_music_master.issues import Issue
from retro_music_master.song.document import Song, Track
from retro_music_master.song.fields import TIMBRES
from retro_music_master.song.folder import Tone
from retro_music_master.song.phrase import ignored_notes

# 警告に示す音符の数の上限
_MAXIMUM_SHOWN = 20


def timbre_names(track: Track, tone: Tone | None) -> list[str]:
    """点のある音色の曲線のうち、音色が対応するものを返す。"""
    if track["type"] == "drum" or tone is None:
        return []
    usable = OVERRIDES[tone.document["tone"]["source"]]
    return [name for name, target in TIMBRES.items() if track[name] and target in usable]


def timbre_value(tone: Tone | None, name: str) -> float | None:
    """曲線に点がないときの、音色の値を返す。音色が対応しない場合は None とする。"""
    target = TIMBRES[name]
    if tone is None or target not in OVERRIDES[tone.document["tone"]["source"]]:
        return None
    return with_defaults(tone.document["tone"])[target]


def timbre_values(tone: Tone) -> dict[str, float]:
    """音色で使える曲線と、点がないときの値を返す。"""
    values = ((name, timbre_value(tone, name)) for name in TIMBRES)
    return {name: value for name, value in values if value is not None}


def uses_timbre(operations: Any) -> bool:
    """操作が、音色の曲線の範囲を変えるかを返す。変える場合は、音色の値が要る。"""
    return isinstance(operations, list) and any(
        isinstance(item, dict)
        and item.get("op") == "edit_curve"
        and str(item.get("path")).rpartition(".")[2] in TIMBRES
        for item in operations
    )


def expression_warnings(
    song: Song, tones: Mapping[str, Tone], tracks: Collection[str] | None = None
) -> list[Issue]:
    """音色に合わず、無視する表現を返す。使えない音色は、別の警告があるため調べない。"""
    warnings = []
    for track in song["tracks"]:
        if track["type"] == "drum" or (tracks is not None and track["id"] not in tracks):
            continue
        reasons = {
            "glide": "和音（poly）のトラックで、glide_from がない",
            "legato": "前の音符の終わりから始まっていない"
            if track["mode"] == "mono"
            else "単音（mono）のトラックでない",
        }
        for name, notes in ignored_notes(track, song["loop_start"]).items():
            if notes:
                message = (
                    f"トラック「{track['id']}」の {len(notes)} 個の音符の {name} を無視します。"
                    f"{reasons[name]}ためです。"
                )
                details = {"path": f"{track['id']}.notes", "value": notes[:_MAXIMUM_SHOWN]}
                warnings.append(Issue("expression_ignored", message, details))
        tone = tones.get(track["tone"])
        if tone is None:
            continue
        usable = timbre_names(track, tone)
        source = tone.document["tone"]["source"]
        for name in TIMBRES:
            if track[name] and name not in usable:
                allowed = [key for key, target in TIMBRES.items() if target in OVERRIDES[source]]
                message = (
                    f"音色「{track['tone']}」の音源（{source}）では {name} を使えないため、"
                    "無視します。"
                )
                details = {"path": f"{track['id']}.{name}", "allowed": allowed}
                warnings.append(Issue("expression_ignored", message, details))
        if tone.document["pitch_mode"] == "unpitched":
            slides = any(note.get("glide") for note in track["notes"])
            for name, used in (("vibrato_curve", track["vibrato_curve"]), ("glide", slides)):
                if used:
                    message = f"音色「{track['tone']}」には音高がないため、{name} を無視します。"
                    details = {"path": f"{track['id']}.{name}"}
                    warnings.append(Issue("expression_ignored", message, details))
    return warnings


def uses_expression(song: Song) -> bool:
    """音色との組み合わせを調べる必要がある表現を、使っているかを返す。"""
    return any(
        any(track.get(name) for name in ("vibrato_curve", *TIMBRES))
        or any(note.get("glide") or note.get("legato") for note in track["notes"])
        for track in song["tracks"]
    )
