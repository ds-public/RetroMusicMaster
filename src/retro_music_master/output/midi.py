"""MIDI の書き出し。変換の規則は documents/07-MidiOutput.md に示す。"""

import math
import struct
from bisect import bisect_right
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from retro_music_master.issues import ContentError, Issue
from retro_music_master.song.curve import Points, value_at
from retro_music_master.song.document import Song, Track, song_end
from retro_music_master.song.fields import EFFECTS, TIMBRES
from retro_music_master.song.folder import Tone
from retro_music_master.song.pitch import note_name
from retro_music_master.song.phrase import glide_length, glides, phrases
from retro_music_master.song.timing import QUARTER, Meters, Tempos
from retro_music_master.storage import file_error, save

MAXIMUM_TONE_TRACKS = 15
PITCH_BEND_RANGE = 12
# 音程の曲線と滑りが、普通の変化幅に収まらない場合に使う
WIDE_BEND_RANGE = 24

_DRUM_CHANNEL = 9
_TONE_CHANNELS = [channel for channel in range(16) if channel != _DRUM_CHANNEL]
# General MIDI で打楽器が決まっている鍵
_STANDARD_KEYS = range(35, 82)
_CURVE_STEP = 10
_A4 = 69
# モジュレーションの最大値に当たる、ビブラートの深さ（半音）
_VIBRATO_DEPTH = 2

# 同じ時刻に書く順番
_NAME, _NOTE_OFF, _TIMING, _SETTING, _BEND, _LOOP, _NOTE_ON = range(7)

_PROGRAM, _CONTROL, _PITCH = 0xC0, 0xB0, 0xE0
_MODULATION, _VOLUME, _PAN, _EXPRESSION, _LEGATO = 1, 7, 10, 11, 68
_REVERB, _CHORUS, _LOOP_POINT = 91, 93, 111
_TEXT_NAME, _TEXT_MARKER, _END, _TEMPO, _METER = 0x03, 0x06, 0x2F, 0x51, 0x58


@dataclass(frozen=True, order=True)
class MidiNote:
    """照合に使う音符。channel は 0 から数える。"""

    start: int
    key: int
    length: int
    velocity: int
    channel: int


@dataclass
class MidiTrack:
    """書き出したトラック。channel と program は 1 から数え、ドラムでは program を None とする。"""

    identifier: str
    channel: int
    program: int | None
    notes: list[MidiNote]


@dataclass
class MidiFile:
    content: bytes
    tracks: list[MidiTrack]
    loops: bool
    warnings: list[Issue] = field(default_factory=list)


class _Events:
    """1つのトラックの出来事。同じ時刻では、種類の順、加えた順に並べる。"""

    def __init__(self, name: str) -> None:
        self._items: list[tuple[int, int, bytes]] = []
        self.meta(0, _NAME, _TEXT_NAME, name.encode("utf-8"))

    def add(self, tick: int, order: int, *data: int) -> None:
        self._items.append((tick, order, bytes(data)))

    def meta(self, tick: int, order: int, kind: int, data: bytes) -> None:
        self._items.append((tick, order, bytes((0xFF, kind)) + _variable(len(data)) + data))

    def chunk(self, end: int) -> bytes:
        self._items.sort(key=lambda item: item[:2])
        parts = []
        position = 0
        for tick, _, data in self._items:
            parts += (_variable(tick - position), data)
            position = tick
        parts += (_variable(end - position), bytes((0xFF, _END, 0)))
        body = b"".join(parts)
        return struct.pack(">4sI", b"MTrk", len(body)) + body


def create_midi(
    song: Song, tones: Mapping[str, Tone], tracks: Collection[str] | None = None
) -> MidiFile:
    """MIDI の内容を作る。変換できない場合は ContentError にする。"""
    used = [track for track in song["tracks"] if tracks is None or track["id"] in tracks]
    channels = _channels(used)
    end, loop = song_end(song), song["loop_start"]
    chunks = [_conductor(song, end, loop)]
    result = []
    for track, channel in zip(used, channels, strict=True):
        events = _Events(track["name"])
        if track["type"] == "drum":
            notes = _drum_notes(track)
        else:
            notes = [
                MidiNote(note["start"], note["pitch"], note["length"], note["velocity"], channel)
                for note in track["notes"]
            ]
            _settings(events, track, channel, end, loop)
            _legato(events, track, channel, loop)
            _bends(events, song, track, channel, end)
        for note in notes:
            events.add(note.start, _NOTE_ON, 0x90 | channel, note.key, note.velocity)
            events.add(note.start + note.length, _NOTE_OFF, 0x80 | channel, note.key, 64)
        chunks.append(events.chunk(end))
        program = track.get("midi_program")
        result.append(MidiTrack(track["id"], channel + 1, program, notes))
    _check_drums(result)
    header = struct.pack(">4sIHHH", b"MThd", 6, 1, len(chunks), QUARTER)
    content = header + b"".join(chunks)
    return MidiFile(content, result, loop is not None, _warnings(used, tones))


def save_midi(path: Path, song: Song, midi: MidiFile, overwrite: bool) -> None:
    """読み直した内容が曲と一致することを確かめて保存する。"""
    try:
        tracks, tempos = read_midi(midi.content)
    except (ValueError, IndexError, struct.error) as error:
        message = f"作った MIDI を読み戻せません（{error}）"
        raise file_error("write_failed", path, message) from error
    expected = [sorted(track.notes) for track in midi.tracks]
    if [sorted(notes) for notes in tracks[1:]] != expected or tempos != _tempos(song):
        raise file_error("write_failed", path, "作った MIDI の内容が、曲と一致しません")
    save(path, midi.content, overwrite)


def read_midi(content: bytes) -> tuple[list[list[MidiNote]], dict[int, int]]:
    """トラックごとの音符と、位置ごとのテンポ（マイクロ秒）を返す。照合に必要な分だけを読む。"""
    name, size, form, count, division = struct.unpack(">4sIHHH", content[:14])
    if (name, size, form, division) != (b"MThd", 6, 1, QUARTER):
        raise ValueError("先頭の情報が正しくありません")
    position = 14
    tracks = []
    tempos: dict[int, int] = {}
    for _ in range(count):
        name, size = struct.unpack(">4sI", content[position : position + 8])
        body = content[position + 8 : position + 8 + size]
        if name != b"MTrk" or len(body) != size:
            raise ValueError("トラックの長さが正しくありません")
        tracks.append(_read_track(body, tempos))
        position += 8 + size
    if position != len(content):
        raise ValueError("末尾に余分な内容があります")
    return tracks, tempos


def _read_track(body: bytes, tempos: dict[int, int]) -> list[MidiNote]:
    notes = []
    sounding: dict[tuple[int, int], tuple[int, int]] = {}
    tick = position = 0
    while position < len(body):
        delta, position = _read_variable(body, position)
        tick += delta
        status = body[position]
        if status == 0xFF:
            kind = body[position + 1]
            size, position = _read_variable(body, position + 2)
            data = body[position : position + size]
            position += size
            if kind == _TEMPO:
                tempos[tick] = int.from_bytes(data)
            elif kind == _END:
                if sounding or position != len(body):
                    raise ValueError("トラックの終わりが正しくありません")
                return notes
            continue
        kind, channel = status & 0xF0, status & 0x0F
        if kind == 0x90:
            key, velocity = body[position + 1 : position + 3]
            if (channel, key) in sounding:
                raise ValueError("同じ高さの音が重なっています")
            sounding[channel, key] = (tick, velocity)
        elif kind == 0x80:
            key = body[position + 1]
            if (channel, key) not in sounding:
                raise ValueError("発音のない離鍵があります")
            start, velocity = sounding.pop((channel, key))
            notes.append(MidiNote(start, key, tick - start, velocity, channel))
        elif kind not in (_PROGRAM, _CONTROL, _PITCH):
            raise ValueError("知らない情報があります")
        position += 2 if kind == _PROGRAM else 3
    raise ValueError("トラックの終わりがありません")


# ---- トラックの内容 ----


def _channels(tracks: list[Track]) -> list[int]:
    count = sum(track["type"] != "drum" for track in tracks)
    if count > MAXIMUM_TONE_TRACKS:
        message = (
            f"MIDI に書き出せる通常のトラックは {MAXIMUM_TONE_TRACKS} 本までです"
            f"（現在は {count} 本）。--track で絞ってください。"
        )
        details = {"path": "tracks", "value": count, "allowed": [0, MAXIMUM_TONE_TRACKS]}
        raise ContentError([Issue("too_many_channels", message, details)])
    available = iter(_TONE_CHANNELS)
    return [
        _DRUM_CHANNEL if track["type"] == "drum" else next(available) for track in tracks
    ]


def _conductor(song: Song, end: int, loop: int | None) -> bytes:
    events = _Events(song["name"])
    for tick, tempo in _tempos(song).items():
        events.meta(tick, _TIMING, _TEMPO, tempo.to_bytes(3))
    meters = {change["start"]: change for change in song["meters"] if change["start"] < end}
    # 小節の途中で拍子を書くと、受け取る側で小節の区切りがずれる
    if loop is not None and Meters(song["meters"]).locate(loop)[1:] == (1, 0):
        meters.setdefault(loop, _active(song["meters"], loop))
    for tick, meter in meters.items():
        unit = meter["unit"]
        data = bytes((meter["beats"], int(math.log2(unit)), 96 // unit, 8))
        events.meta(tick, _TIMING, _METER, data)
    if loop is not None:
        events.meta(loop, _LOOP, _TEXT_MARKER, b"loopStart")
        events.add(loop, _LOOP, _CONTROL, _LOOP_POINT, 0)
        events.meta(end, _LOOP, _TEXT_MARKER, b"loopEnd")
    return events.chunk(end)


def _tempos(song: Song) -> dict[int, int]:
    """書き出すテンポを、四分音符あたりのマイクロ秒で返す。"""
    end, loop = song_end(song), song["loop_start"]
    changes = {change["start"]: change for change in song["tempos"] if change["start"] < end}
    if loop is not None:
        changes.setdefault(loop, _active(song["tempos"], loop))
    return {tick: _round(60_000_000 / changes[tick]["bpm"]) for tick in sorted(changes)}


def _active(changes: list[dict[str, Any]], tick: int) -> dict[str, Any]:
    return [change for change in changes if change["start"] <= tick][-1]


def _settings(
    events: _Events, track: Track, channel: int, end: int, loop: int | None
) -> None:
    """音色番号、音量、定位、曲線を書く。ループ開始点では、戻ったときのために書き直す。"""
    restored = {0, loop or 0}
    events.add(0, _SETTING, _PROGRAM | channel, track["midi_program"] - 1)
    for tick in sorted(restored):
        events.add(tick, _SETTING, _CONTROL | channel, _VOLUME, _round(track["volume"] * 127))
        for number, name in ((_REVERB, "reverb"), (_CHORUS, "chorus")):
            if track[name]:
                value = _round(track[name] * 127)
                events.add(tick, _SETTING, _CONTROL | channel, number, value)
        if not track["pan_curve"]:
            events.add(tick, _SETTING, _CONTROL | channel, _PAN, _pan(track["pan"]))
    for number, name, convert in (
        (_PAN, "pan_curve", lambda value: _pan(track["pan"] + value)),
        (_EXPRESSION, "volume_curve", lambda value: _round(value * 127)),
        (_MODULATION, "vibrato_curve", lambda value: _round(value / _VIBRATO_DEPTH * 127)),
    ):
        for tick, value in _curve_values(track[name], end, restored, convert):
            events.add(tick, _SETTING, _CONTROL | channel, number, value)


def _legato(events: _Events, track: Track, channel: int, loop: int | None) -> None:
    """つなぐ音の前に 127、次に普通の音を鳴らす前に 0 を書く。"""
    groups = phrases(track, loop)
    if len(groups) == len(track["notes"]):
        return
    # ループで戻った音は、必ず鳴らし直す
    values = {0: 0, loop or 0: 0}
    previous = 0
    for note, value in ((note, 127 if index else 0) for g in groups for index, note in enumerate(g)):
        if value != previous:
            values[note["start"]] = value
        previous = value
    for tick, value in sorted(values.items()):
        events.add(tick, _SETTING, _CONTROL | channel, _LEGATO, value)


def _slides(song: Song, track: Track) -> list[tuple[int, int, int]]:
    """滑る範囲と、始まりでの音程の差を返す。和音のトラックでは、他の音も動くため変換しない。"""
    if track["mode"] != "mono":
        return []
    sources = glides(track, song["loop_start"])
    slides = []
    for note in track["notes"]:
        # 周によって変えられないため、2周目以降に合わせる
        source = sources[note["id"]].later if note["id"] in sources else None
        if source is not None and source != note["pitch"]:
            start = note["start"]
            slides.append((start, start + glide_length(note), source - note["pitch"]))
    return slides


def _bends(events: _Events, song: Song, track: Track, channel: int, end: int) -> None:
    """音程の曲線と滑りを、ピッチベンドで書く。"""
    curve, slides = track["pitch_curve"], _slides(song, track)
    if not curve and not slides:
        return
    tempos = Tempos(song["tempos"])
    restored = {0, song["loop_start"] or 0}
    ticks = _curve_ticks(curve, end) | restored
    for start, finish, _ in slides:
        ticks.update(range(start, finish, _CURVE_STEP), (finish,))
    starts = [slide[0] for slide in slides]

    def value(tick: int) -> float:
        result = value_at(curve, tick, 0)
        index = bisect_right(starts, tick) - 1
        if index >= 0 and tick < slides[index][1]:
            start, finish, offset = slides[index]
            first, last = tempos.seconds(start), tempos.seconds(finish)
            result += offset * (last - tempos.seconds(tick)) / (last - first)
        return result

    values = {tick: value(tick) for tick in sorted(ticks)}
    wide = max(map(abs, values.values())) > PITCH_BEND_RANGE
    width = WIDE_BEND_RANGE if wide else PITCH_BEND_RANGE
    # ピッチベンドの変化幅を選び、設定した後に選択を解除する
    for number, setting in (
        (101, 0), (100, 0), (6, width), (38, 0), (101, 127), (100, 127),
    ):  # fmt: skip
        events.add(0, _SETTING, _CONTROL | channel, number, setting)
    previous = None
    for tick, semitones in values.items():
        bend = _bend(semitones, width)
        if bend != previous or tick in restored:
            events.add(tick, _BEND, _PITCH | channel, bend & 0x7F, bend >> 7)
        previous = bend


def _pan(value: float) -> int:
    return _round(64 + 63 * min(max(value, -1), 1))


def _bend(semitones: float, width: int) -> int:
    return min(max(_round(8192 + 8192 * semitones / width), 0), 16383)


def _curve_values(
    curve: Points, end: int, restored: Iterable[int], convert: Callable[[float], int]
) -> Iterator[tuple[int, int]]:
    """曲線の値が変わる位置と、変換した値を返す。restored の位置では、同じ値でも返す。"""
    if not curve:
        return
    previous = None
    for tick in sorted(_curve_ticks(curve, end) | set(restored)):
        value = convert(value_at(curve, tick, 0))
        if value != previous or tick in restored:
            yield tick, value
        previous = value


def _curve_ticks(curve: Points, end: int) -> set[int]:
    """曲線の値を書く位置を返す。直線の途中は、細かく区切る。"""
    ticks = set()
    for index, (tick, value, join) in enumerate(curve):
        if tick > end:
            break
        ticks.add(tick)
        following = curve[index + 1] if index + 1 < len(curve) else None
        if following and join == "linear" and following[1] != value:
            ticks.update(range(tick, min(following[0], end), _CURVE_STEP))
    return ticks


def _drum_notes(track: Track) -> list[MidiNote]:
    """鍵とトラックの音量を、強さに含めた音符を返す。聞こえない音符は省く。"""
    volumes = {key["key"]: key["volume"] * track["volume"] for key in track["keys"]}
    notes = []
    for note in track["notes"]:
        level = volumes[note["pitch"]] * value_at(track["volume_curve"], note["start"], 1)
        if level > 0:
            velocity = max(1, _round(note["velocity"] * level))
            notes.append(
                MidiNote(note["start"], note["pitch"], note["length"], velocity, _DRUM_CHANNEL)
            )
    return notes


def _check_drums(tracks: list[MidiTrack]) -> None:
    """ドラムトラックの間で、同じ鍵の音が重ならないことを確かめる。"""
    notes = sorted(
        ((note, track.identifier) for track in tracks if track.program is None
         for note in track.notes),
        key=lambda item: (item[0].key, item[0].start),
    )  # fmt: skip
    for (first, before), (second, after) in zip(notes, notes[1:], strict=False):
        if first.key == second.key and first.start + first.length > second.start:
            message = (
                f"ドラムトラック「{before}」と「{after}」で、{note_name(first.key)}（{first.key}）の"
                f"音符が {second.start} tick で重なっています。MIDI では1つのチャンネルに"
                "まとまるため、音符を短くするか、--track で別々に書き出してください。"
            )
            details = {"path": after, "value": [before, after]}
            raise ContentError([Issue("midi_key_overlap", message, details)])


# ---- 警告 ----


def _warnings(tracks: list[Track], tones: Mapping[str, Tone]) -> list[Issue]:
    message = "MIDI に音色は含まれません。受け取る側の音源によって、音が変わります。"
    warnings = [Issue("tone_not_included", message)]
    for track in tracks:
        name = track["id"]
        if track["type"] == "drum":
            warnings.extend(_drum_warnings(track))
            continue
        names = [key for key in ("vibrato_curve", *TIMBRES, *EFFECTS) if track[key]]
        names += [key for key in ("glide", "legato") if any(n.get(key) for n in track["notes"])]
        if names:
            message = (
                f"トラック「{name}」の次の表現は、MIDI に反映しないか、受け取る側によって"
                f"変わります: {'、'.join(names)}。"
            )
            details = {"path": name, "value": names}
            warnings.append(Issue("expression_approximated", message, details))
        if track["tone"] in tones:
            if tones[track["tone"]].document["pitch_mode"] == "unpitched":
                message = (
                    f"トラック「{name}」の音色には音高がありません。"
                    "受け取る側では、音階のある音になります。"
                )
                warnings.append(Issue("unpitched_as_notes", message, {"path": name}))
    return warnings


def _drum_warnings(track: Track) -> Iterator[Issue]:
    name = track["id"]
    used = {note["pitch"] for note in track["notes"]}
    lost = []
    if track["pan"] or track["pan_curve"]:
        lost.append("左右の定位")
    if any(track[name] for name in EFFECTS):
        lost.append("効果")
    if any(key["pitch"] != _A4 for key in track["keys"] if key["key"] in used):
        lost.append("鍵ごとの鳴らす音高")
    if any(_changes(track["volume_curve"], note) for note in track["notes"]):
        lost.append("音符の途中での音量の変化")
    omitted = len(track["notes"]) - len(_drum_notes(track))
    if omitted:
        lost.append(f"音量が 0 の音符（{omitted} 個）")
    if lost:
        message = f"ドラムトラック「{name}」の次の内容は、MIDI に反映しません: {'、'.join(lost)}。"
        yield Issue("drum_approximated", message, {"path": name})
    unusual = sorted(used - set(_STANDARD_KEYS))
    if unusual:
        message = (
            f"ドラムトラック「{name}」に、General MIDI で打楽器が決まっていない鍵があります: "
            f"{'、'.join(map(note_name, unusual))}。"
        )
        details = {"path": name, "value": unusual, "allowed": [35, 81]}
        yield Issue("nonstandard_drum_key", message, details)


def _changes(curve: Points, note: Mapping[str, int]) -> bool:
    start, end = note["start"], note["start"] + note["length"]
    if not curve or curve[-1][0] <= start or curve[0][0] >= end:
        return False
    ticks = [point[0] for point in curve if start < point[0] < end]
    return len({value_at(curve, tick, 1) for tick in (start, *ticks, end - 1)}) > 1


# ---- 数値 ----


def _variable(value: int) -> bytes:
    """可変長の数値にする。上位から 7 ビットずつ並べる。"""
    parts = [value & 0x7F]
    while value := value >> 7:
        parts.append(value & 0x7F | 0x80)
    return bytes(reversed(parts))


def _read_variable(content: bytes, position: int) -> tuple[int, int]:
    value = 0
    while True:
        byte = content[position]
        position += 1
        value = value << 7 | byte & 0x7F
        if byte < 0x80:
            return value, position


def _round(value: float) -> int:
    return math.floor(value + 0.5)
