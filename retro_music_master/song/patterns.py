"""preset_patterns に置いた定番パターン。形式と規則は documents/13-Patterns.md に示す。"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from retro_music_master.issues import ContentError, Issue, IssueError
from retro_music_master.json_text import parse
from retro_music_master.song.document import Song, Track, find
from retro_music_master.song.folder import Tone, import_tone, same_sound
from retro_music_master.song.pitch import HIGHEST_NOTE, LOWEST_NOTE, note_name
from retro_music_master.song.presets import PRESET_FOLDER
from retro_music_master.song.timing import Meters, bar_length
from retro_music_master.song.tone import TONE_EXTENSION, tone_name
from retro_music_master.storage import read_bytes

PATTERN_FOLDER = PRESET_FOLDER.parent / "preset_patterns"
# 1 回に加えられる小節数
MAXIMUM_BARS = 999


@dataclass(frozen=True)
class Source:
    """パターンの音源。名前は、preset_patterns の中のフォルダ名と同じにする。"""

    label: str
    description: str
    # 使えるプリセット音色のフォルダ
    folders: tuple[str, ...]
    # 既存のトラックに加えるときに、割り当て済みでもよい音色の音源
    engines: frozenset[str]


# 音色一覧と同じ表記にする
SOURCES = {
    "PSG": Source(
        "PSG・SSG",
        "ファミコン風。矩形波、三角波、ノイズだけを使う",
        ("PSG",),
        frozenset({"psg", "wavetable"}),
    ),
    "FM": Source(
        "OPN・OPM 風 FM",
        "レトロ PC 風。FM に、PSG・SSG のノイズなどを組み合わせる",
        ("FM", "PSG"),
        frozenset({"opn", "opl2", "opl3", "dx7", "psg", "wavetable"}),
    ),
    "PCM": Source(
        "PCM",
        "スーパーファミコン風。生楽器に似せた、少しチープな PCM だけを使う",
        ("PCM",),
        frozenset({"pcm"}),
    ),
}

# 打楽器の役割ごとの、General MIDI の鍵と名前
ROLES = {
    "big_drum": (35, "大太鼓"),
    "kick": (36, "バスドラム"),
    "rim": (37, "リムショット"),
    "snare": (38, "スネア"),
    "clap": (39, "ハンドクラップ"),
    "hat": (42, "クローズハイハット"),
    "pedal_hat": (44, "ペダルハイハット"),
    "tom_low": (45, "低いタム"),
    "open_hat": (46, "オープンハイハット"),
    "crash": (49, "クラッシュシンバル"),
    "tom_high": (50, "高いタム"),
    "ride": (51, "ライドシンバル"),
    "tambourine": (54, "タンバリン"),
    "cowbell": (56, "カウベル"),
    "conga_high": (62, "高いコンガ"),
    "conga_low": (64, "低いコンガ"),
    "shaker": (70, "シェイカー"),
    "claves": (75, "クラベス"),
    "woodblock": (76, "ウッドブロック"),
}

_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,31}")
_LANE = re.compile(r"[.1-9-]*")


@dataclass(frozen=True)
class Kit:
    """打楽器に使う音色と、鳴らす音高、鍵の音量。"""

    path: Path
    pitch: int
    volume: float


@dataclass(frozen=True)
class Pattern:
    source: str
    id: str
    genre: str
    label: str
    description: str
    meter: tuple[int, int]
    bars: int
    tempo: tuple[int, int]
    kits: Mapping[str, Kit]
    # 開始、長さ（tick）、役割、強さ
    notes: tuple[tuple[int, int, str, int], ...]

    @property
    def length(self) -> int:
        return self.bars * bar_length({"beats": self.meter[0], "unit": self.meter[1]})


@dataclass(frozen=True)
class Placed:
    """パターンを加える操作。tones は、操作の前に登録する音色とする。"""

    operations: list[dict[str, Any]]
    tones: tuple[Tone, ...]
    track: str
    start: int
    end: int
    count: int


def load_patterns(source: str, folder: Path = PATTERN_FOLDER) -> tuple[list[Pattern], list[Issue]]:
    """音源のパターンをファイル名の順に返す。読めないファイルは除き、理由も返す。"""
    patterns: list[Pattern] = []
    issues: list[Issue] = []
    for path in sorted((folder / source).glob("*.json")):
        try:
            loaded = _read_file(source, parse(read_bytes(path)))
            names = [pattern.id for pattern in (*patterns, *loaded)]
            repeated = next((name for name in names if names.count(name) > 1), None)
            if repeated:
                raise ValueError(f"id「{repeated}」が重複しています")
            patterns += loaded
        except IssueError as error:
            issues.append(_problem(path, str(error)))
        except KeyError as error:
            issues.append(_problem(path, f"{error.args[0]} がありません"))
        except (TypeError, ValueError, AttributeError, OverflowError) as error:
            issues.append(_problem(path, str(error)))
    return patterns, issues


def _problem(path: Path, reason: str) -> Issue:
    message = f"パターンのファイル {path.name} を使えません。{reason}"
    return Issue("invalid_pattern", message, {"file": str(path)})


def _read_file(source: str, document: dict[str, Any]) -> list[Pattern]:
    genre, kits = _text(document["genre"]), document["tones"]
    return [_read_pattern(source, genre, kits, item) for item in document["patterns"]]


def _read_pattern(
    source: str, genre: str, kits: dict[str, Any], item: dict[str, Any]
) -> Pattern:
    name = _text(item["id"])
    if not _IDENTIFIER.fullmatch(name):
        raise ValueError(f"id「{name}」は、英小文字で始まる英小文字、数字、_ にしてください")
    try:
        beats, unit = (_whole(value, 1, 32) for value in item["meter"])
        if unit not in (1, 2, 4, 8, 16, 32):
            raise ValueError(f"拍子の分母に {unit} は使えません")
        bars, step = _whole(item["bars"], 1, 16), _whole(item["step"], 1, 1920)
        slowest, fastest = (_whole(value, 1, 999) for value in item["tempo"])
        pattern = Pattern(
            source, name, genre, _text(item["label"]), _text(item["description"]),
            (beats, unit), bars, (slowest, fastest),
            {role: _kit(source, role, kits) for role in item["lanes"]}, (),
        )  # fmt: skip
        notes = []
        for role, lane in item["lanes"].items():
            notes += _read_lane(role, _text(lane), step, pattern.length)
    except ValueError as error:
        raise ValueError(f"パターン「{name}」: {error}") from error
    if not notes:
        raise ValueError(f"パターン「{name}」: 音符がありません")
    return Pattern(**{**vars(pattern), "notes": tuple(sorted(notes))})


def _read_lane(role: str, text: str, step: int, length: int) -> list[tuple[int, int, str, int]]:
    """1 文字を 1 区切りとして読む。数字は強さ、- は前の音を延ばす、. は休み。"""
    lane = text.replace(" ", "").replace("|", "")
    if not _LANE.fullmatch(lane):
        raise ValueError(f"{role} に使える文字は、1～9、-、.、空白、| だけです")
    if len(lane) * step != length:
        raise ValueError(f"{role} は {len(lane)} 区切りですが、{length / step:g} 区切り必要です")
    if re.search(r"(^|\.)-", lane):
        raise ValueError(f"{role} の - は、数字に続けて書いてください")
    return [
        (match.start() * step, len(match[0]) * step, role, round(int(match[0][0]) * 127 / 9))
        for match in re.finditer(r"[1-9]-*", lane)
    ]


def _kit(source: str, role: str, kits: dict[str, Any]) -> Kit:
    if role not in ROLES:
        raise ValueError(f"打楽器「{role}」は使えません。使える名前: {'、'.join(ROLES)}")
    if role not in kits:
        raise ValueError(f"tones に「{role}」の音色がありません")
    item = kits[role]
    name = _text(item["tone"])
    folder, _, stem = name.partition("/")
    path = PRESET_FOLDER / folder / f"{stem}{TONE_EXTENSION}"
    allowed = SOURCES[source].folders
    if folder not in allowed or re.search(r"[/\\]|^\.", stem):
        raise ValueError(f"音色「{name}」は使えません。{'、'.join(allowed)} の音色を指定してください")
    if not path.is_file():
        raise ValueError(f"音色「{name}」がありません")
    volume = item["volume"]
    if isinstance(volume, bool) or not isinstance(volume, int | float) or not 0 <= volume <= 1:
        raise ValueError(f"「{role}」の volume は 0～1 にしてください")
    return Kit(path, _whole(item["pitch"], LOWEST_NOTE, HIGHEST_NOTE), volume)


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{value!r} は、空でない文字列にしてください")
    return value


def _whole(value: Any, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{value!r} は、{minimum}～{maximum} の整数にしてください")
    return value


def place_pattern(
    song: Song,
    tones: Mapping[str, Tone],
    pattern: Pattern,
    bar: int,
    bars: int,
    track: str | None = None,
    replace: bool = False,
) -> Placed:
    """bar 小節目から bars 小節の間、パターンを繰り返して加える操作を作る。曲は変えない。

    track を省くと、新しいトラックを作る。replace では、範囲で始まる音符を先に消す。
    """
    for name, value in (("bar", bar), ("bars", bars)):
        if not 1 <= value <= MAXIMUM_BARS:
            allowed = [1, MAXIMUM_BARS]
            message = f"{name} は 1～{MAXIMUM_BARS} にしてください。"
            raise _error("out_of_range", message, value=value, allowed=allowed)
    meters = Meters(song["meters"])
    start, end = meters.bar_start(bar), meters.bar_start(bar + bars)
    _check_place(song, meters, pattern, start, end)
    added: dict[str, Tone] = {}
    if track is None:
        track = _free_track(song)
        definition = {
            "id": track,
            "type": "drum",
            "name": f"ドラム（{pattern.label}）",
            "keys": [_assign(song, tones, added, role, kit) for role, kit in pattern.kits.items()],
        }
        operations: list[dict[str, Any]] = [{"op": "add_track", "track": definition}]
    else:
        target = find(song["tracks"], track)
        if target is None:
            raise _error("unknown_reference", f"トラック「{track}」はありません。", value=track)
        operations = _use_track(song, tones, added, pattern, target)
        if replace:
            names = [note["id"] for note in target["notes"] if start <= note["start"] < end]
            if names:
                operations.append({"op": "remove_notes", "ids": names})
    notes = [
        {"start": at, "length": min(length, end - at), "pitch": ROLES[role][0], "velocity": velocity}
        for offset in range(start, end, pattern.length)
        for position, length, role, velocity in pattern.notes
        if (at := offset + position) < end
    ]
    operations.append({"op": "add_notes", "track": track, "notes": notes})
    return Placed(operations, tuple(added.values()), track, start, end, len(notes))


def _check_place(song: Song, meters: Meters, pattern: Pattern, start: int, end: int) -> None:
    beats, unit = pattern.meter
    # 範囲の先頭で有効な拍子と、範囲の中の変更点を調べる
    before = [change for change in song["meters"] if change["start"] <= start][-1:]
    inside = [change for change in song["meters"] if start < change["start"] < end]
    for change in (*before, *inside):
        if (change["beats"], change["unit"]) != pattern.meter:
            place = meters.locate(max(start, change["start"]))[0]
            message = (
                f"このパターンは {beats}/{unit} 拍子です。"
                f"{place} 小節目は {change['beats']}/{change['unit']} 拍子のため、加えられません。"
            )
            raise _error("meter_mismatch", message, value=place, allowed=f"{beats}/{unit}")
    if song["length"] is not None and end > song["length"]:
        message = (
            f"範囲の終わり（{meters.text(end)}）が、曲末（{meters.text(song['length'])}）を超えます。"
            "小節数を減らすか、曲末を後ろへ動かしてください。"
        )
        raise _error("out_of_range", message, value=end, allowed=song["length"])


def _use_track(
    song: Song, tones: Mapping[str, Tone], added: dict[str, Tone], pattern: Pattern, track: Track
) -> list[dict[str, Any]]:
    """既存のドラムトラックで足りない鍵だけを割り当てる。割り当て済みの鍵は変えない。"""
    if track["type"] != "drum":
        message = f"リズムは、ドラムのトラックにだけ加えられます。「{track['name']}」は音色のトラックです。"
        raise _error("invalid_type", message, value=track["id"])
    source, operations = SOURCES[pattern.source], []
    assigned = {item["key"]: item["tone"] for item in track["keys"]}
    for role, kit in pattern.kits.items():
        key, label = ROLES[role]
        if key not in assigned:
            assigned_key = _assign(song, tones, added, role, kit)
            operations.append({"op": "set_key", "track": track["id"], **assigned_key})
            continue
        tone = tones.get(assigned[key])
        if tone and tone.document["tone"]["source"] not in source.engines:
            message = (
                f"「{track['name']}」の{label}（{note_name(key)}）には、{source.label} では使えない音色"
                f"「{assigned[key]}」が割り当てられています。新しいトラックに加えてください。"
            )
            raise _error("source_mismatch", message, value=assigned[key], track=track["id"])
    return operations


def _assign(
    song: Song, tones: Mapping[str, Tone], added: dict[str, Tone], role: str, kit: Kit
) -> dict[str, Any]:
    """鍵の割り当てを返す。同じ内容の音色が登録済みなら、それを使う。"""
    tone = import_tone(tone_name(kit.path), kit.path)
    known = {**tones, **added}
    used = {item["id"]: item for item in (*song["tones"], *(item.entry for item in added.values()))}
    name = next(
        (name for name, entry in used.items() if same_sound(entry, known.get(name), tone)), None
    )
    if name is None:
        name, number = tone.entry["id"], 2
        while name in used:
            # 同じ ID の別の音色は、変えずに残す
            name, number = f"{tone.entry['id'][:28]}_{number}", number + 1
        added[name] = import_tone(name, kit.path)
    return {"key": ROLES[role][0], "tone": name, "pitch": kit.pitch, "volume": kit.volume}


def _free_track(song: Song) -> str:
    names = {track["id"] for track in song["tracks"]}
    name, number = "drum", 2
    while name in names:
        name, number = f"drum{number}", number + 1
    return name


def _error(code: str, message: str, **details: Any) -> ContentError:
    return ContentError([Issue(code, message, details)])
