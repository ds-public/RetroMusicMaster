"""曲の検証と照会。

検証に合格した曲は、省略された項目を初期値で補い、決まった順に並べた辞書として返す。
"""

import difflib
import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from retro_music_master.issues import ContentError, Issue
from retro_music_master.song.fields import (
    EFFECTS,
    FORMAT,
    JOINS,
    MANAGED_FIELDS,
    MAXIMUM_ECHO_SECONDS,
    MAXIMUM_NOTE_SECONDS,
    MAXIMUM_NOTES,
    MAXIMUM_POINTS,
    MAXIMUM_TICK,
    MAXIMUM_TONES,
    MAXIMUM_TRACKS,
    METER_FIELDS,
    NOTE_FIELDS,
    PHRASE_FIELDS,
    READABLE_VERSIONS,
    REQUIRED,
    SONG_FIELDS,
    SONG_NAMES,
    TONE_NAME,
    TRACK_FIELDS,
    UNITS,
    VERSION,
    Choice,
    Curve,
    Field,
    Flag,
    Group,
    Number,
    Rows,
    Text,
    note_fields,
    position,
)
from retro_music_master.song.phrase import phrases
from retro_music_master.song.pitch import HIGHEST_NOTE, LOWEST_NOTE, note_name, note_number
from retro_music_master.song.timing import (
    QUARTER,
    Meters,
    PositionRangeError,
    Tempos,
    bar_length,
)

type Song = dict[str, Any]
type Track = dict[str, Any]
type Note = dict[str, Any]

_IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,31}")
_NOTE_ID = re.compile(r"n([1-9][0-9]{0,15})")
_NOTE_LIKE = re.compile(r"n[0-9]+")
_WINDOWS_NAMES = re.compile(r"con|prn|aux|nul|com[0-9]|lpt[0-9]")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_MAXIMUM_NAME = 200
_POINT = position("位置")
_NOTE_KEYS = ("id", *NOTE_FIELDS)


def new_song(name: str) -> Song:
    """120 BPM、4/4 で、音色とトラックのない曲を返す。"""
    raw = {"format": FORMAT, "version": VERSION, "revision": 1, "next_note": 1, "name": name}
    return validate(raw)


def validate(value: Any) -> Song:
    """曲を検証する。誤りがあれば、見つかったものをまとめて ContentError にする。"""
    checker = Checker()
    song = checker.song(value)
    checker.finish()
    checker.relations(song)
    checker.finish()
    return song


def copy_song(song: Song) -> Song:
    """トラックや音符を編集しても、元の曲に影響しない複製を返す。"""
    return {
        **song,
        **{f"{name}_settings": dict(song[f"{name}_settings"]) for name in EFFECTS},
        "tones": [dict(tone) for tone in song["tones"]],
        "tracks": [
            {**track, "notes": [dict(note) for note in track["notes"]]}
            for track in song["tracks"]
        ],
    }


def song_end(song: Song) -> int:
    """曲末の tick を返す。"""
    if song["length"] is not None:
        return song["length"]
    return automatic_end(song)


def automatic_end(song: Song) -> int:
    """最後の音符がある小節の終わりを返す。音符がなければ、最初の小節の終わりとする。"""
    last = max((_end(note) for note in all_notes(song)), default=0)
    return Meters(song["meters"]).bar_end(last) if last else bar_length(song["meters"][0])


def all_notes(song: Song) -> Iterable[Note]:
    return (note for track in song["tracks"] for note in track["notes"])


def find(items: Iterable[dict[str, Any]], identifier: Any) -> dict[str, Any] | None:
    return next((item for item in items if item["id"] == identifier), None)


def default_value(field: Field) -> Any:
    """編集しても定義に影響しない初期値を返す。"""
    if isinstance(field, Rows):
        return [dict(row) for row in field.default]
    if isinstance(field, Group):
        return {name: default_value(item) for name, item in field.fields.items()}
    return list(field.default) if isinstance(field, Curve) else field.default


def unknown_field(path: str, name: Any) -> str:
    """項目がないことを示す文を返す。ほかの場所で使う項目なら、その場所も示す。"""
    message = f"「{path[:100]}」という項目はありません。"
    head = str(name).partition(".")[0]
    for fields, place in (
        (note_fields("tone"), f"通常のトラックの音符の項目です。n1.{head} のように書きます。"),
        (TRACK_FIELDS["tone"], f"通常のトラックの項目です。melody.{head} のように書きます。"),
        (TRACK_FIELDS["drum"], "ドラムトラックの項目です。"),
        (SONG_FIELDS, f"曲の項目です。トラック名を付けずに {str(name)[:100]} と書きます。"),
    ):
        if head in fields:
            return f"{message}{head} は、{place}"
    return message


def suggestion(name: Any, names: Iterable[str]) -> dict[str, str]:
    close = difflib.get_close_matches(str(name)[:100], list(names), n=1)
    return {"suggestion": close[0]} if close else {}


def note_order(note: Note) -> tuple[int, int]:
    return note["start"], note["pitch"]


def compact(note: Note) -> Note:
    """初期値のままの、滑りとレガートの項目を除く。"""
    return {
        name: value
        for name, value in note.items()
        if name not in PHRASE_FIELDS or value != PHRASE_FIELDS[name].default
    }


def tone_file_name(identifier: str, digest: str) -> str:
    return f"{identifier}-{digest[:8]}.rtone.json"


class Checker:
    """誤りを集めながら値を調べる。誤りがある場合、戻り値は使えない。

    meters を渡すと、小節・拍と音名で書かれた値を tick とノート番号に直す。
    """

    def __init__(self, meters: Meters | None = None) -> None:
        self.issues: list[Issue] = []
        self._meters = meters

    def finish(self) -> None:
        if self.issues:
            raise ContentError(self.issues)

    def report(self, code: str, path: str, message: str, **details: Any) -> None:
        self.issues.append(Issue(code, message, {"path": path, **details}))

    # ---- 項目ごとの検証 ----

    def value(self, field: Field, value: Any, path: str) -> Any:
        if isinstance(field, Number):
            return self._number(field, value, path)
        if isinstance(field, Text):
            return self._text(field, value, path)
        if isinstance(field, Rows):
            return self._rows(field, value, path)
        if isinstance(field, Curve):
            return self._curve(field, value, path)
        if isinstance(field, Group):
            return self.object(field.fields, value, path)
        if isinstance(field, Flag):
            return value if isinstance(value, bool) else self._type(path, value, "true か false")
        if not isinstance(value, str):
            return self._type(path, value, "文字列")
        if isinstance(field, Choice) and value not in field.values:
            allowed = list(field.values)
            message = f"「{path}」は {'、'.join(allowed)} から選んでください。"
            self.report("out_of_range", path, message, value=value[:100], allowed=allowed)
        return value

    def object(self, fields: Mapping[str, Field], value: Any, path: str) -> dict[str, Any]:
        """決まった項目を持つオブジェクトを調べ、初期値を補う。"""
        if not self.keys(fields, value, path):
            return {}
        result = {}
        for name, field in fields.items():
            inner = f"{path}.{name}" if path else name
            if name in value:
                result[name] = self.value(field, value[name], inner)
            elif field.default is REQUIRED:
                self.report("missing_field", inner, f"「{inner}」が必要です。")
            else:
                result[name] = default_value(field)
        return result

    def keys(self, names: Iterable[str], value: Any, path: str) -> bool:
        """オブジェクトであることと、未知の項目がないことを調べる。"""
        if not isinstance(value, dict):
            self._type(path, value, "オブジェクト")
            return False
        names = tuple(names)
        for name in value:
            if name not in names:
                inner = f"{path}.{name}" if path else name
                message = unknown_field(inner, name)
                self.report("unknown_field", inner, message, **suggestion(name, names))
        return True

    def _type(self, path: str, value: Any, expected: str) -> None:
        target = f"「{path}」" if path else "曲全体"
        message = f"{target}には{expected}を指定してください。"
        self.report("invalid_type", path, message, value=_shown(value))

    def _number(self, field: Number, value: Any, path: str) -> Any:
        if value is None and field.optional:
            return None
        if isinstance(value, str) and field.kind and self._meters:
            value = self._converted(field, value, path)
            if value is None:
                return None
        if isinstance(value, bool) or not isinstance(value, int | float):
            expected = {"position": "tick の整数", "pitch": "ノート番号"}.get(field.kind, "数値")
            if self._meters and field.kind:
                expected += "か、" + ("小節:拍" if field.kind == "position" else "音名")
            if field is NOTE_FIELDS["length"]:
                # 位置と同じ「小節:拍」で書かれやすいため、単位を示す
                expected = f"tick の整数（四分音符は {QUARTER}）"
            return self._type(path, value, expected)
        if not field.minimum <= value <= field.maximum:
            limits = f"{field.minimum}〜{field.maximum}"
            if field.kind == "pitch":
                limits = f"{note_name(LOWEST_NOTE)}〜{note_name(HIGHEST_NOTE)}（{limits}）"
            message = f"「{path}」は {limits} の範囲で指定してください。"
            allowed = [field.minimum, field.maximum]
            self.report("out_of_range", path, message, value=_shown(value), allowed=allowed)
            return None
        rounded = value if isinstance(value, int) else round(value, field.digits)
        if rounded == int(rounded):
            return int(rounded)
        return self._type(path, value, "整数") if field.integer else rounded

    def _converted(self, field: Number, text: str, path: str) -> int | None:
        assert self._meters is not None
        try:
            return self._meters.parse(text) if field.kind == "position" else note_number(text)
        except PositionRangeError as error:
            code, message = "out_of_range", str(error)
        except ValueError as error:
            code, message = "invalid_type", str(error)
        self.report(code, path, message, value=text[:100])
        return None

    def _text(self, field: Text, value: Any, path: str) -> Any:
        if value is None and field.optional:
            return None
        if not isinstance(value, str):
            return self._type(path, value, "文字列")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            self.report("out_of_range", path, f"「{path}」に、保存できない文字があります。")
            return None
        if field.name and (
            not value.strip()
            or len(value) > _MAXIMUM_NAME
            or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in value)
        ):
            message = f"「{path}」は、改行などを含まない1〜{_MAXIMUM_NAME}文字にしてください。"
            self.report("out_of_range", path, message, value=value[:_MAXIMUM_NAME])
        return value

    def _list(self, value: Any, path: str, maximum: int) -> list[Any]:
        if not isinstance(value, list):
            self._type(path, value, "配列")
            return []
        if len(value) > maximum:
            message = f"「{path}」は {maximum} 個までです（現在は {len(value)} 個）。"
            self.report("out_of_range", path, message, value=len(value), allowed=[0, maximum])
            return []
        return value

    def _rows(self, field: Rows, value: Any, path: str) -> list[dict[str, Any]]:
        before = len(self.issues)
        rows: list[dict[str, Any]] = []
        is_meters = field.fields is METER_FIELDS
        original = self._meters
        for number, item in enumerate(self._list(value, path, field.maximum), 1):
            inner = f"{path}.{number}"
            row = self.object(field.fields, item, inner)
            if is_meters and row.get("unit") and row["unit"] not in UNITS:
                message = f"「{inner}.unit」は {'、'.join(map(str, UNITS))} から選んでください。"
                details = {"value": row["unit"], "allowed": list(UNITS)}
                self.report("out_of_range", f"{inner}.unit", message, **details)
            rows.append(row)
            # 拍子の並びの中の位置は、その前までに並べた拍子で数える
            if is_meters and original and len(self.issues) == before and _ascending(rows):
                self._meters = Meters(rows)
        self._meters = original
        if len(self.issues) > before:
            return []
        rows.sort(key=lambda row: row[field.key])
        self._unique((row[field.key] for row in rows), path, field.key)
        if field.from_start and (not rows or rows[0]["start"] != 0):
            message = f"「{path}」には、曲頭（0 tick）の指定が必要です。"
            self.report("out_of_range", path, message, allowed=0)
        elif is_meters and len(self.issues) == before:
            self._bars(rows, path)
        return rows

    def _bars(self, meters: list[dict[str, Any]], path: str) -> None:
        for previous, change in zip(meters, meters[1:], strict=False):
            if (change["start"] - previous["start"]) % bar_length(previous):
                message = (
                    f"{change['start']} tick の拍子の変更が、小節の先頭にありません。"
                    f"前の拍子は1小節 {bar_length(previous)} tick です。"
                )
                self.report("meter_not_at_bar", path, message, value=change["start"])
                return

    def _curve(self, field: Curve, value: Any, path: str) -> list[list[Any]]:
        before = len(self.issues)
        points = []
        for number, item in enumerate(self._list(value, path, MAXIMUM_POINTS), 1):
            inner = f"{path}.{number}"
            if not isinstance(item, list) or len(item) not in (2, 3):
                self._type(inner, item, " [位置, 値, つなぎ方] の配列")
                continue
            join = item[2] if len(item) == 3 else JOINS[0]
            if join not in JOINS:
                message = f"「{inner}」のつなぎ方は {'、'.join(JOINS)} から選んでください。"
                details = {"value": _shown(join), "allowed": list(JOINS)}
                self.report("out_of_range", inner, message, **details)
            tick = self._number(_POINT, item[0], inner)
            points.append([tick, self._number(field.value, item[1], inner), join])
        if len(self.issues) > before:
            return []
        points.sort(key=lambda point: point[0])
        hint = "値を急に変えるには、前の点のつなぎ方を step にしてください。"
        self._unique((point[0] for point in points), path, "位置", hint)
        return points

    def _unique(self, values: Iterable[Any], path: str, label: str, hint: str = "") -> None:
        for value, count in Counter(values).items():
            if count > 1:
                message = f"「{path}」で、{label} の {value} が重複しています。{hint}"
                self.report("duplicate_id", path, message, value=value)

    # ---- 曲の構造 ----

    def song(self, value: Any) -> Song:
        if not isinstance(value, dict):
            self._type("", value, "オブジェクト")
            self.finish()
        if value.get("format") != FORMAT:
            message = "RetroMusicMaster の曲ではありません。"
            self.report("out_of_range", "format", message, allowed=FORMAT)
            self.finish()
        version = value.get("version")
        if type(version) is not int or version not in READABLE_VERSIONS:
            versions = "、".join(map(str, READABLE_VERSIONS))
            message = f"対応していない形式の版です。対応しているのは {versions} です。"
            self.report("unsupported_version", "version", message, allowed=VERSION)
            self.finish()
        self.keys(SONG_NAMES, value, "")
        fields = {**MANAGED_FIELDS, **SONG_FIELDS}
        known = {name: item for name, item in value.items() if name in fields}
        result = {"format": FORMAT, "version": VERSION, **self.object(fields, known, "")}
        tones = self._list(value.get("tones", []), "tones", MAXIMUM_TONES)
        result["tones"] = [self._tone(tone, number) for number, tone in enumerate(tones, 1)]
        tracks = self._list(value.get("tracks", []), "tracks", MAXIMUM_TRACKS)
        result["tracks"] = [
            self.track(track, f"tracks.{number}") for number, track in enumerate(tracks, 1)
        ]
        return result

    def identifier(self, value: Any, path: str, track: bool) -> bool:
        """音色またはトラックに付ける ID を調べる。"""
        if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
            message = (
                f"「{path}」は、英小文字で始まる32文字以内の英小文字、数字、_ にしてください。"
            )
        elif track and (value in SONG_NAMES or _NOTE_LIKE.fullmatch(value)):
            message = f"「{value}」は、楽曲の項目名や音符の ID と紛らわしいため使えません。"
        elif not track and _WINDOWS_NAMES.fullmatch(value):
            message = f"「{value}」は、Windows でファイル名に使えません。"
        else:
            return True
        shown = value[:100] if isinstance(value, str) else None
        self.report("out_of_range", path, message, value=shown)
        return False

    def _tone(self, value: Any, number: int) -> dict[str, str]:
        path = f"tones.{number}"
        names = ("id", "file", "sha256")
        if not self.keys((*names, "name", "label"), value, path):
            return {}
        missing = [name for name in names if name not in value]
        for name in missing:
            self.report("missing_field", f"{path}.{name}", f"「{path}.{name}」が必要です。")
        if missing or not self.identifier(value["id"], f"{path}.id", track=False):
            return {}
        digest = value["sha256"]
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            message = f"「{path}.sha256」は、64桁の16進数にしてください。"
            self.report("out_of_range", f"{path}.sha256", message)
        elif value["file"] != tone_file_name(value["id"], digest):
            # 曲フォルダの外を指す名前も、ここで防ぐ
            expected = tone_file_name(value["id"], digest)
            message = f"「{path}.file」は「{expected}」にしてください。"
            self.report("out_of_range", f"{path}.file", message, allowed=expected)
        # label は、表示名の項目を name に揃える前に保存した曲に残っている
        shown = value.get("name", value.get("label"))
        name = self.value(TONE_NAME, shown, f"{path}.name")
        named = {} if name is None else {"name": name}
        return {"id": value["id"], **named, "file": value["file"], "sha256": digest}

    def track(self, value: Any, path: str) -> Track:
        """トラックを調べる。ID が正しければ、以後の場所は ID で示す。"""
        if not isinstance(value, dict):
            self._type(path, value, "オブジェクト")
            return {}
        if "id" in value and self.identifier(value["id"], f"{path}.id", track=True):
            path = value["id"]
        kind = value.get("type", "tone")
        if not isinstance(kind, str) or kind not in TRACK_FIELDS:
            self.value(TRACK_FIELDS["tone"]["type"], kind, f"{path}.type")
            return {}
        settings = {name: item for name, item in value.items() if name != "notes"}
        result = self.object(TRACK_FIELDS[kind], settings, path)
        if "name" not in value:
            result["name"] = result.get("id")
        notes = self._list(value.get("notes", []), f"{path}.notes", MAXIMUM_NOTES)
        result["notes"] = [
            self._note(note, f"{path}.notes.{number}", kind) for number, note in enumerate(notes, 1)
        ]
        return result

    def _note(self, value: Any, path: str, kind: str) -> Note:
        # 音符は数が多いため、正しい形のものは先に見分ける
        if type(value) is dict and tuple(value) == _NOTE_KEYS:
            identifier, start, length, pitch, velocity = value.values()
            if (
                type(start) is type(length) is type(pitch) is type(velocity) is int
                and 0 <= start <= MAXIMUM_TICK
                and 1 <= length <= MAXIMUM_TICK
                and LOWEST_NOTE <= pitch <= HIGHEST_NOTE
                and 1 <= velocity <= 127
                and type(identifier) is str
                and _NOTE_ID.fullmatch(identifier)
            ):
                return dict(value)
        definitions = note_fields(kind)
        if not self.keys(("id", *definitions), value, path):
            return {}
        identifier = value.get("id")
        if "id" not in value:
            self.report("missing_field", f"{path}.id", f"「{path}.id」が必要です。")
        elif not isinstance(identifier, str) or not _NOTE_ID.fullmatch(identifier):
            message = f"「{path}.id」は、n と番号にしてください。"
            self.report("out_of_range", f"{path}.id", message)
        else:
            path = identifier
        fields = {name: item for name, item in value.items() if name in definitions}
        return compact({"id": identifier, **self.object(definitions, fields, path)})

    # ---- 項目どうしの関係 ----

    def relations(self, song: Song) -> None:
        """個々の値が正しい曲で、ID、参照、時刻、重なりを調べる。"""
        tracks = song["tracks"]
        self._unique((tone["id"] for tone in song["tones"]), "tones", "id")
        self._unique((track["id"] for track in tracks), "tracks", "id")
        self._note_ids(song)
        total = sum(len(track["notes"]) for track in tracks)
        if total > MAXIMUM_NOTES:
            message = f"音符は1曲で {MAXIMUM_NOTES} 個までです（現在は {total} 個）。"
            self.report("out_of_range", "tracks", message, value=total, allowed=[0, MAXIMUM_NOTES])
        tones = [tone["id"] for tone in song["tones"]]
        for track in tracks:
            if track["type"] == "tone":
                self._tone_reference(track["tone"], tones, f"{track['id']}.tone")
            else:
                for number, key in enumerate(track["keys"], 1):
                    path = f"{track['id']}.keys.{number}.tone"
                    self._tone_reference(key["tone"], tones, path)
        meters = Meters(song["meters"])
        self._times(song, meters)
        self._echo(song)
        for track in tracks:
            track["notes"].sort(key=note_order)
            self._assigned(track, meters)
            self._overlaps(track, meters)
            self._phrases(track, song["loop_start"], Tempos(song["tempos"]))

    def _note_ids(self, song: Song) -> None:
        identifiers = [note["id"] for note in all_notes(song)]
        if len(set(identifiers)) != len(identifiers):
            self._unique(identifiers, "tracks", "音符の id")
        highest = max((int(identifier[1:]) for identifier in identifiers), default=0)
        if highest >= song["next_note"]:
            message = f"「next_note」は、使用中の番号より大きい {highest + 1} 以上にしてください。"
            self.report("out_of_range", "next_note", message, value=song["next_note"])

    def _tone_reference(self, identifier: str, tones: list[str], path: str) -> None:
        if identifier not in tones:
            message = f"音色「{identifier[:100]}」は登録されていません。"
            details = {"value": identifier[:100], **suggestion(identifier, tones)}
            self.report("unknown_reference", path, message, **details)

    def _times(self, song: Song, meters: Meters) -> None:
        tempos = Tempos(song["tempos"])
        end = song_end(song)
        # 最も遅いテンポでも上限に収まる長さは、秒に直さない
        slowest = min(change["bpm"] for change in song["tempos"])
        safe_length = slowest * QUARTER * MAXIMUM_NOTE_SECONDS / 60
        for note in all_notes(song):
            length = note["length"]
            path = f"{note['id']}.length"
            if _end(note) > end:
                message = (
                    f"{_describe(note, meters)}が、"
                    f"曲末（{meters.text(end)}、{end} tick）を超えています。"
                )
                # 開始位置から曲末を超えている場合は、長さではなく開始位置を示す
                name, limits = ("length", [1, end - note["start"]])
                if note["start"] >= end:
                    name, limits = ("start", [0, end - 1])
                details = {"value": note[name], "allowed": limits}
                self.report("out_of_range", f"{note['id']}.{name}", message, **details)
            elif length > safe_length:
                seconds = tempos.seconds(_end(note)) - tempos.seconds(note["start"])
                if seconds > MAXIMUM_NOTE_SECONDS:
                    message = (
                        f"音符の長さは {MAXIMUM_NOTE_SECONDS} 秒までです。"
                        f"{_describe(note, meters)}は {seconds:.1f} 秒あります。"
                    )
                    self.report("out_of_range", path, message, value=length)
        duration = tempos.seconds(end)
        minutes = song["maximum_minutes"]
        if duration > minutes * 60:
            message = (
                f"曲の長さは、最大時間の {minutes} 分（{minutes * 60} 秒）までです"
                f"（現在は {duration:.1f} 秒）。"
            )
            details = {"value": round(duration, 1), "allowed": [0, minutes * 60]}
            self.report("out_of_range", "length", message, **details)
        loop_start = song["loop_start"]
        if loop_start is not None and loop_start >= end:
            message = f"ループ開始点は、曲末（{end} tick）より前にしてください。"
            details = {"value": loop_start, "allowed": [0, end - 1]}
            self.report("out_of_range", "loop_start", message, **details)

    def _assigned(self, track: Track, meters: Meters) -> None:
        if track["type"] != "drum":
            return
        keys = {key["key"] for key in track["keys"]}
        for note in track["notes"]:
            if note["pitch"] not in keys:
                message = (
                    f"トラック「{track['id']}」の鍵 {note_name(note['pitch'])} に、"
                    f"音色の割り当てがありません（{_describe(note, meters)}）。"
                )
                details = {"value": note["pitch"], "allowed": sorted(keys)}
                self.report("unassigned_key", f"{note['id']}.pitch", message, **details)

    def _echo(self, song: Song) -> None:
        settings = song["echo_settings"]
        length = settings["time"] * settings["repeats"]
        seconds = Tempos(song["tempos"][:1]).seconds(length)
        if seconds > MAXIMUM_ECHO_SECONDS:
            message = (
                f"エコーの長さ（time × repeats）は、曲頭のテンポで {MAXIMUM_ECHO_SECONDS} 秒までです"
                f"（現在は {seconds:.1f} 秒）。time か repeats を小さくしてください。"
            )
            self.report("out_of_range", "echo_settings", message, value=round(seconds, 1))

    def _phrases(self, track: Track, loop_start: int | None, tempos: Tempos) -> None:
        """レガートでつないだ音の長さを調べる。"""
        for notes in phrases(track, loop_start):
            if len(notes) == 1:
                continue
            seconds = tempos.seconds(_end(notes[-1])) - tempos.seconds(notes[0]["start"])
            if seconds > MAXIMUM_NOTE_SECONDS:
                message = (
                    f"レガートでつないだ音の長さは、合わせて {MAXIMUM_NOTE_SECONDS} 秒までです"
                    f"（{notes[0]['id']} からの音は {seconds:.1f} 秒）。途中の音符の legato を"
                    "外してください。"
                )
                path = f"{notes[-1]['id']}.legato"
                self.report("out_of_range", path, message, value=round(seconds, 1))

    def _overlaps(self, track: Track, meters: Meters) -> None:
        """開始順に並んだ音符から、重なりを探す。"""
        mono = track["mode"] == "mono"
        latest: dict[int, Note] = {}
        for note in track["notes"]:
            line = 0 if mono else note["pitch"]
            previous = latest.get(line)
            if previous and note["start"] < _end(previous):
                kind = "単音のトラック" if mono else "トラック"
                message = (
                    f"{kind}「{track['id']}」で、{_describe(previous, meters)}と、"
                    f"{_describe(note, meters)}が重なっています。"
                )
                value = [previous["id"], note["id"]]
                self.report("note_overlap", track["id"], message, value=value)
            if not previous or _end(note) > _end(previous):
                latest[line] = note


def _ascending(rows: list[dict[str, Any]]) -> bool:
    starts = [row["start"] for row in rows]
    return starts[0] == 0 and all(a < b for a, b in zip(starts, starts[1:], strict=False))


def _shown(value: Any) -> Any:
    """結果の JSON に含められる、短い形の値を返す。"""
    if isinstance(value, dict | list):
        try:
            return json.dumps(value, ensure_ascii=False)[:100]
        except RecursionError:
            return type(value).__name__
    if isinstance(value, str):
        return value[:100]
    # 無限大と非数は JSON で返せない
    return str(value) if isinstance(value, float) and not math.isfinite(value) else value


def _end(note: Note) -> int:
    return note["start"] + note["length"]


def _describe(note: Note, meters: Meters) -> str:
    return f"{meters.text(note['start'])} の {note_name(note['pitch'])}"
