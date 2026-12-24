"""曲を変更する操作。一覧は documents/05-Commands.md に示す。

操作は並び順に適用し、すべてを適用した後の状態を検証する。音符の重なりなど、途中の
状態の誤りは問わない。
"""

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from retro_music_master.issues import ContentError, Issue
from retro_music_master.song.curve import (
    Points,
    add_offsets,
    replace_range,
    standalone,
    value_at,
    vibrato,
)
from retro_music_master.song.document import (
    Checker,
    Note,
    Song,
    Track,
    compact,
    copy_song,
    default_value,
    find,
    note_order,
    song_end,
    suggestion,
    validate,
)
from retro_music_master.song.expression import timbre_value
from retro_music_master.song.fields import (
    KEY_FIELDS,
    MAXIMUM_NOTES,
    MAXIMUM_TICK,
    MAXIMUM_TRACKS,
    NOTE_FIELDS,
    PHRASE_FIELDS,
    REQUIRED,
    TONE_NAME,
    TRACK_FIELDS,
    Curve,
    Number,
    note_fields,
    position,
)
from retro_music_master.song.folder import Tone
from retro_music_master.song.paths import locate
from retro_music_master.song.pitch import HIGHEST_NOTE
from retro_music_master.song.timing import Meters

_TICKS = Number(-MAXIMUM_TICK, MAXIMUM_TICK, 0, "移動する量（tick）", integer=True)
_SEMITONES = Number(-HIGHEST_NOTE, HIGHEST_NOTE, 0, "移調する量（半音）", integer=True)
_TIMES = Number(1, MAXIMUM_NOTES, 1, "繰り返しの回数", integer=True)
_INDEX = Number(1, MAXIMUM_TRACKS, REQUIRED, "表示順。1から数える", integer=True)
_VELOCITY = NOTE_FIELDS["velocity"]
_VELOCITY_CHANGE = Number(-126, 126, 0, "強さに足す値", integer=True)
_VELOCITY_SCALE = Number(0.01, 100, 1, "強さに掛ける値")
_DEPTH = Number(0.01, 12, 0.3, "揺れの深さ（半音）")
_PERIOD = Number(8, 7680, 160, "揺れの周期（tick）", integer=True)
_OFFSET = Number(-24, 24, 0, "元の音程との差（半音）")
_FROM = position("範囲の開始")
_TO = position("範囲の終了。この位置は含まない")


@dataclass
class Edited:
    """変更後の曲と、変更箇所。"""

    song: Song
    changed: list[dict[str, Any]] = field(default_factory=list)
    added: list[dict[str, Any]] = field(default_factory=list)
    removed: list[dict[str, Any]] = field(default_factory=list)


def apply_operations(
    song: Song, operations: Any, tones: Mapping[str, Tone] | None = None
) -> Edited:
    """元の曲を変えずに、操作を適用した曲を返す。誤りがあれば ContentError にする。

    tones は、音色の曲線の範囲を変えるときに、範囲の外の値を保つために使う。
    """
    if not isinstance(operations, list) or not operations:
        message = "operations には、1つ以上の操作の配列を指定してください。"
        raise ContentError([Issue("invalid_type", message, {"path": "operations"})])
    editor = _Editor(copy_song(song), tones or {})
    for number, operation in enumerate(operations, 1):
        editor.apply(number, operation)
    try:
        editor.result.song = validate(editor.song)
    except ContentError as error:
        raise ContentError([editor.explain(issue) for issue in error.issues]) from error
    return editor.result


class _Editor:
    def __init__(self, song: Song, tones: Mapping[str, Tone]) -> None:
        self.song = song
        self._tones = tones
        self.result = Edited(song)
        self._number = 0
        # 音符の ID から、音符と所属するトラックを探す
        self._notes = {
            note["id"]: (note, track) for track in song["tracks"] for note in track["notes"]
        }
        # 変更した場所や ID から、最後に変更した操作の番号を探す
        self._touched: dict[str, int] = {}
        # 保存前の音符の ID を、入力での呼び方に直す
        self._labels: dict[str, str] = {}

    def apply(self, number: int, operation: Any) -> None:
        self._number = number
        try:
            if not isinstance(operation, dict):
                raise _error("invalid_type", "", "操作はオブジェクトで指定してください。")
            name = operation.get("op")
            if not isinstance(name, str) or name not in OPERATIONS:
                message = f"「op」は {'、'.join(OPERATIONS)} から選んでください。"
                details = {"allowed": list(OPERATIONS), **suggestion(name, OPERATIONS)}
                raise _error("unknown_field", "op", message, **details)
            arguments = {key: item for key, item in operation.items() if key != "op"}
            _check_arguments(OPERATIONS[name], arguments)
            OPERATIONS[name].handler(self, arguments)
        except ContentError as error:
            for issue in error.issues:
                issue.details.setdefault("operation", number)
            raise

    def explain(self, issue: Issue) -> Issue:
        """全体の検証で見つかった誤りに、原因の操作を添える。"""
        path = issue.details.get("path", "")
        value = issue.details.get("value")
        head, dot, rest = path.partition(".")
        related = [path, head, *(value if isinstance(value, list) else [])]
        numbers = [self._touched[name] for name in related if name in self._touched]
        details = {**issue.details, "path": self._labels.get(head, head) + dot + rest}
        if isinstance(value, list):
            details["value"] = [self._labels.get(item, item) for item in value]
        if numbers:
            details["operation"] = max(numbers)
        return Issue(issue.code, issue.message, details)

    # ---- 値と順番 ----

    def _set(self, arguments: dict[str, Any]) -> None:
        path = arguments["path"]
        place = locate(self.song, path)
        if place.field is None:
            raise _error("out_of_range", path, f"「{path}」は変更できません。")
        checker = self._checker()
        value = checker.value(place.field, arguments["value"], path)
        checker.finish()
        self._assign(place.owner, place.name, value, path)

    def _unset(self, arguments: dict[str, Any]) -> None:
        path = arguments["path"]
        place = locate(self.song, path)
        if place.field is None or place.field.default is REQUIRED:
            raise _error("out_of_range", path, f"「{path}」には初期値がありません。")
        value = default_value(place.field)
        if place.owner is place.track and place.name == "name":
            value = place.track["id"]
        self._assign(place.owner, place.name, value, path)

    def _assign(self, owner: dict[str, Any], name: str, value: Any, path: str) -> None:
        change = {"operation": self._number, "path": path, "before": None, "after": value}
        if name in PHRASE_FIELDS:
            change["before"] = owner.get(name, PHRASE_FIELDS[name].default)
            # 検証と同じ並びにするため、いったん外して加え直す
            items = {**{key: item for key, item in owner.items() if key != name}, name: value}
            owner.clear()
            owner.update(_ordered(items))
        else:
            change["before"] = owner[name]
            owner[name] = value
        self.result.changed.append(change)
        # 曲の設定の組は、項目名より前の部分でも探せるようにする
        self._touch(path, owner.get("id"), path.partition(".")[0])

    # ---- トラックと鍵 ----

    def _add_track(self, arguments: dict[str, Any]) -> None:
        tracks = self.song["tracks"]
        value = arguments["track"]
        if not isinstance(value, dict):
            raise _error("invalid_type", "track", "「track」にはオブジェクトを指定してください。")
        notes = value.get("notes", [])
        checker = self._checker()
        track = checker.track({key: item for key, item in value.items() if key != "notes"}, "track")
        checker.finish()
        if find(tracks, track["id"]):
            message = f"トラック「{track['id']}」はすでにあります。"
            raise _error("duplicate_id", "track.id", message, value=track["id"])
        index = len(tracks) + 1
        if "index" in arguments:
            index = self._index(arguments["index"], index)
        tracks.insert(index - 1, track)
        self._touch(track["id"])
        identifiers = self._append(
            track, self._new_notes(notes, "track.notes", track), "track.notes"
        )
        self._added(track, identifiers)

    def _move_track(self, arguments: dict[str, Any]) -> None:
        tracks = self.song["tracks"]
        track = self._track(arguments["id"], "id")
        index = self._index(arguments["index"], len(tracks))
        before = tracks.index(track) + 1
        tracks.insert(index - 1, tracks.pop(before - 1))
        path = f"{track['id']}.index"
        change = {"operation": self._number, "path": path, "before": before, "after": index}
        self.result.changed.append(change)

    def _remove_track(self, arguments: dict[str, Any]) -> None:
        track = self._track(arguments["id"], "id")
        self.song["tracks"] = [item for item in self.song["tracks"] if item is not track]
        for note in track["notes"]:
            del self._notes[note["id"]]
        self._removed(track=track["id"], notes=[note["id"] for note in track["notes"]])

    def _set_key(self, arguments: dict[str, Any]) -> None:
        track = self._drum_track(arguments["track"])
        values = {name: item for name, item in arguments.items() if name != "track"}
        checker = self._checker()
        number = checker.value(KEY_FIELDS["key"], values["key"], "key")
        checker.finish()
        # 割り当て済みの鍵では、指定しない項目をそのまま残す
        before = next((key for key in track["keys"] if key["key"] == number), None)
        after = checker.object(KEY_FIELDS, {**(before or {}), **values}, "")
        checker.finish()
        others = [key for key in track["keys"] if key is not before]
        track["keys"] = sorted([*others, after], key=lambda key: key["key"])
        self._key_changed(track, number, before, after)

    def _remove_key(self, arguments: dict[str, Any]) -> None:
        track = self._drum_track(arguments["track"])
        checker = self._checker()
        number = checker.value(KEY_FIELDS["key"], arguments["key"], "key")
        checker.finish()
        before = next((key for key in track["keys"] if key["key"] == number), None)
        if before is None:
            message = f"トラック「{track['id']}」の鍵 {number} は割り当てられていません。"
            allowed = [key["key"] for key in track["keys"]]
            raise _error("unknown_reference", "key", message, value=number, allowed=allowed)
        used = [note["id"] for note in track["notes"] if note["pitch"] == number]
        if used:
            message = f"鍵 {number} は {len(used)} 個の音符で使われているため、削除できません。"
            raise _error("key_in_use", "key", message, value=used[:20])
        track["keys"] = [key for key in track["keys"] if key is not before]
        self._key_changed(track, number, before, None)

    def _key_changed(self, track: Track, number: int, before: Any, after: Any) -> None:
        path = f"{track['id']}.keys.{number}"
        change = {"operation": self._number, "path": path, "before": before, "after": after}
        self.result.changed.append(change)
        self._touch(track["id"])

    # ---- 音符 ----

    def _add_notes(self, arguments: dict[str, Any]) -> None:
        track = self._track(arguments["track"], "track")
        notes = self._new_notes(arguments["notes"], "notes", track)
        if not notes:
            raise _error("out_of_range", "notes", "追加する音符がありません。")
        self._added(track, self._append(track, notes, "notes"))

    def _replace_notes(self, arguments: dict[str, Any]) -> None:
        track = self._track(arguments["track"], "track")
        removed = [note["id"] for note in track["notes"]]
        # 音符の数の上限は、置き換えた後の数で調べる
        for identifier in removed:
            del self._notes[identifier]
        track["notes"] = []
        notes = self._new_notes(arguments["notes"], "notes", track)
        self._touch(track["id"])
        self._removed(track=track["id"], notes=removed)
        self._added(track, self._append(track, notes, "notes"))

    def _update_notes(self, arguments: dict[str, Any]) -> None:
        items = arguments["notes"]
        if not isinstance(items, list) or not items:
            raise _error("invalid_type", "notes", "「notes」には1つ以上の音符を指定してください。")
        checker = self._checker()
        changes = []
        for number, item in enumerate(items, 1):
            path = f"notes.{number}"
            if not checker.keys(("id", *NOTE_FIELDS, *PHRASE_FIELDS), item, path):
                continue
            entry = self._notes.get(item.get("id")) if isinstance(item.get("id"), str) else None
            if entry is None:
                message = _missing_note(item.get("id"))
                checker.report("unknown_reference", f"{path}.id", message)
                continue
            definitions = note_fields(entry[1]["type"])
            # ドラムトラックで使えない項目を調べる
            checker.keys(("id", *definitions), item, path)
            values = {
                name: checker.value(definitions[name], value, f"{path}.{name}")
                for name, value in item.items()
                if name in definitions
            }
            if not values:
                message = f"「{path}」に、変える項目がありません。"
                checker.report("missing_field", path, message)
            changes.append((entry[0], values))
        checker.finish()
        for note, values in changes:
            for name, value in values.items():
                self._assign(note, name, value, f"{note['id']}.{name}")

    def _move_notes(self, arguments: dict[str, Any]) -> None:
        ticks = self._amount(_TICKS, arguments, "ticks")
        semitones = self._amount(_SEMITONES, arguments, "semitones")
        if not ticks and not semitones:
            message = "「ticks」と「semitones」の少なくとも一方に、0 以外を指定してください。"
            raise _error("missing_field", "ticks", message)
        notes = self._targets(arguments)
        for note, _ in notes:
            note["start"] += ticks
            _transpose(note, semitones)
            self._touch(note["id"])
        change = {
            "operation": self._number,
            "notes": [note["id"] for note, _ in notes],
            "ticks": ticks,
            "semitones": semitones,
        }
        self.result.changed.append(change)

    def _copy_notes(self, arguments: dict[str, Any]) -> None:
        track = self._track(arguments["track"], "track")
        target = track
        if "to_track" in arguments:
            target = self._track(arguments["to_track"], "to_track")
        start, end = self._range(arguments)
        checker = self._checker()
        at = checker.value(position("置く位置"), arguments["at"], "at")
        checker.finish()
        semitones = self._amount(_SEMITONES, arguments, "semitones")
        times = self._amount(_TIMES, arguments, "times")
        source = _in_range(track, start, end)
        if len(self._notes) + len(source) * times > MAXIMUM_NOTES:
            total = len(self._notes) + len(source) * times
            message = f"音符は1曲で {MAXIMUM_NOTES} 個までです（複製すると {total} 個）。"
            raise _error("out_of_range", "times", message, value=total)
        copies = [
            _transpose({**note, "start": note["start"] - start + at + (end - start) * count}, semitones)
            for count in range(times)
            for note in source
        ]
        if target["type"] == "drum":
            copies = [
                {name: item for name, item in note.items() if name not in PHRASE_FIELDS}
                for note in copies
            ]
        # 誤りがあった場合は、元の音符の ID で示す
        self._added(target, self._append(target, copies, None))

    def _remove_notes(self, arguments: dict[str, Any]) -> None:
        by_track: dict[str, list[str]] = {}
        for note, track in self._targets(arguments):
            by_track.setdefault(track["id"], []).append(note["id"])
            del self._notes[note["id"]]
        for track in self.song["tracks"]:
            if track["id"] in by_track:
                track["notes"] = [note for note in track["notes"] if note["id"] in self._notes]
                self._removed(track=track["id"], notes=by_track[track["id"]])

    def _set_velocity(self, arguments: dict[str, Any]) -> None:
        definitions = {"velocity": _VELOCITY, "add": _VELOCITY_CHANGE, "scale": _VELOCITY_SCALE}
        names = [name for name in definitions if name in arguments]
        if len(names) != 1:
            message = "「velocity」「add」「scale」のうち、1つだけを指定してください。"
            raise _error("missing_field", "velocity", message)
        name = names[0]
        amount = self._amount(definitions[name], arguments, name)
        notes = [note for note, _ in self._targets(arguments)]
        before = [note["velocity"] for note in notes]
        limited = []
        for note in notes:
            if name == "velocity":
                value = amount
            elif name == "add":
                value = note["velocity"] + amount
            else:
                value = math.floor(note["velocity"] * amount + 0.5)
            note["velocity"] = min(max(value, _VELOCITY.minimum), _VELOCITY.maximum)
            if note["velocity"] != value:
                limited.append(note["id"])
            self._touch(note["id"])
        after = [note["velocity"] for note in notes]
        change = {
            "operation": self._number,
            "notes": [note["id"] for note in notes],
            "velocity_before": [min(before), max(before)],
            "velocity_after": [min(after), max(after)],
            "limited": limited,
        }
        self.result.changed.append(change)

    # ---- 変化曲線 ----

    def _edit_curve(self, arguments: dict[str, Any]) -> None:
        path = arguments["path"]
        place = locate(self.song, path)
        if not isinstance(place.field, Curve):
            message = f"「{path}」は変化曲線ではありません。melody.volume_curve のように書きます。"
            raise _error("invalid_type", "path", message)
        start, end = self._range(arguments)
        checker = self._checker()
        points = checker.value(place.field, arguments["points"], "points")
        checker.finish()
        outside = [point[0] for point in points if not start <= point[0] < end]
        if outside:
            message = f"点の位置は、範囲（{start}〜{end - 1} tick）の中にしてください。"
            details = {"value": outside[0], "allowed": [start, end - 1]}
            raise _error("out_of_range", "points", message, **details)
        curve, neutral = place.value, place.field.neutral
        if neutral is None:
            assert place.track
            neutral = timbre_value(self._tones.get(place.track["tone"]), place.name)
            if neutral is None and not curve:
                message = (
                    f"音色「{place.track['tone']}」は {place.name} に対応していないか、使えません。"
                )
                raise _error("out_of_range", "path", message, value=path)
        if points:
            inner, close = standalone(points, start), not self._reaches_end(end)
        else:
            # 点を消した範囲は、前後の値を直線で結ぶ
            inner, close = [[start, value_at(curve, start, neutral), "linear"]], True
        changed = replace_range(curve, start, end, inner, neutral, close)
        self._assign_curve(place.track, place.name, changed, start, end)

    def _add_vibrato(self, arguments: dict[str, Any]) -> None:
        track = self._pitched_track(arguments["track"])
        start, end = self._range(arguments)
        depth = self._amount(_DEPTH, arguments, "depth")
        period = self._amount(_PERIOD, arguments, "period")
        if end - start < period:
            message = f"範囲（{end - start} tick）は、周期（{period} tick）以上の長さにしてください。"
            raise _error("out_of_range", "to", message, value=end, allowed=start + period)
        self._bend(track, start, end, vibrato(start, end, depth, period), True)

    def _add_slide(self, arguments: dict[str, Any]) -> None:
        track = self._pitched_track(arguments["track"])
        start, end = self._range(arguments)
        first = self._amount(_OFFSET, arguments, "from_semitones")
        last = self._amount(_OFFSET, arguments, "to_semitones")
        if not first and not last:
            message = (
                "「from_semitones」と「to_semitones」の少なくとも一方に、"
                "0 以外を指定してください。"
            )
            raise _error("missing_field", "from_semitones", message)
        # 元の音程に戻らない場合は、範囲が終わる直前まで動かし、終わりで瞬時に戻す
        finish = end - 1 if last else end
        offsets = [(start, first), (finish, last)] if finish > start else [(start, last)]
        self._bend(track, start, end, offsets, not last or not self._reaches_end(end))

    def _bend(
        self, track: Track, start: int, end: int, offsets: list[tuple[int, float]], close: bool
    ) -> None:
        curve = track["pitch_curve"]
        inner = add_offsets(curve, start, end, offsets, 0)
        changed = replace_range(curve, start, end, inner, 0, close)
        self._assign_curve(track, "pitch_curve", changed, start, end)

    def _reaches_end(self, end: int) -> bool:
        """範囲が曲末まで届くかを返す。曲末で元の値に戻すと、余韻の音程や音量が急に変わる。"""
        has_end = self.song["length"] is not None or bool(self._notes)
        return has_end and end >= song_end(self.song)

    def _assign_curve(self, track: Track, name: str, curve: Points, start: int, end: int) -> None:
        path = f"{track['id']}.{name}"
        definition = TRACK_FIELDS[track["type"]][name]
        checker = self._checker()
        curve = checker.value(definition, curve, path)
        checker.finish()
        # 点が多くなるため、値の代わりに数を示す
        change = {
            "operation": self._number,
            "path": path,
            "range": [start, end],
            "points_before": len(track[name]),
            "points_after": len(curve),
        }
        track[name] = curve
        self.result.changed.append(change)
        self._touch(path, track["id"])

    # ---- 音色 ----

    def _registered(self, identifier: Any) -> dict[str, str]:
        entry = find(self.song["tones"], identifier)
        if entry is None:
            names = [tone["id"] for tone in self.song["tones"]]
            message = f"音色「{str(identifier)[:100]}」は登録されていません。"
            raise _error("unknown_reference", "id", message, **suggestion(identifier, names))
        return entry

    def _set_tone_name(self, arguments: dict[str, Any]) -> None:
        entry = self._registered(arguments["id"])
        checker = self._checker()
        name = checker.value(TONE_NAME, arguments["name"], "name")
        checker.finish()
        path = f"tones.{entry['id']}.name"
        change = {"operation": self._number, "path": path, "before": entry.get("name"), "after": name}
        entry["name"] = name
        self.result.changed.append(change)

    def _remove_tone(self, arguments: dict[str, Any]) -> None:
        identifier = arguments["id"]
        tones = self.song["tones"]
        self._registered(identifier)
        users = [
            track["id"]
            for track in self.song["tracks"]
            if identifier in (track.get("tone"), *(key["tone"] for key in track.get("keys", ())))
        ]
        if users:
            message = f"音色「{identifier}」は、トラック {'、'.join(users)} で使われています。"
            raise _error("tone_in_use", "id", message, value=users)
        self.song["tones"] = [tone for tone in tones if tone["id"] != identifier]
        self._removed(tone=identifier)

    # ---- 共通の処理 ----

    def _checker(self) -> Checker:
        return Checker(Meters(self.song["meters"]))

    def _amount(self, definition: Number, arguments: dict[str, Any], name: str) -> int:
        checker = self._checker()
        value = checker.value(definition, arguments.get(name, definition.default), name)
        checker.finish()
        return value

    def _index(self, value: Any, maximum: int) -> int:
        checker = self._checker()
        index = checker.value(_INDEX, value, "index")
        checker.finish()
        if index > maximum:
            message = f"「index」は 1〜{maximum} の範囲で指定してください。"
            raise _error("out_of_range", "index", message, value=index, allowed=[1, maximum])
        return index

    def _track(self, identifier: Any, path: str) -> Track:
        track = find(self.song["tracks"], identifier)
        if track is None:
            names = [item["id"] for item in self.song["tracks"]]
            message = f"トラック「{str(identifier)[:100]}」はありません。"
            raise _error("unknown_reference", path, message, **suggestion(identifier, names))
        return track

    def _pitched_track(self, identifier: Any) -> Track:
        track = self._track(identifier, "track")
        if track["type"] == "drum":
            message = f"ドラムトラック「{track['id']}」の音程は変えられません。"
            raise _error("out_of_range", "track", message, value=track["id"])
        return track

    def _drum_track(self, identifier: Any) -> Track:
        track = self._track(identifier, "track")
        if track["type"] != "drum":
            message = f"トラック「{track['id']}」はドラムトラックではありません。"
            raise _error("out_of_range", "track", message, value=track["id"])
        return track

    def _new_notes(self, values: Any, path: str, track: Track) -> list[Note]:
        if not isinstance(values, list):
            raise _error("invalid_type", path, f"「{path}」には音符の配列を指定してください。")
        if len(self._notes) + len(values) > MAXIMUM_NOTES:
            total = len(self._notes) + len(values)
            message = f"音符は1曲で {MAXIMUM_NOTES} 個までです（追加すると {total} 個）。"
            raise _error("out_of_range", path, message, value=total)
        checker = self._checker()
        definitions = note_fields(track["type"])
        notes = [
            checker.object(definitions, value, f"{path}.{number}")
            for number, value in enumerate(values, 1)
        ]
        checker.finish()
        return notes

    def _append(self, track: Track, notes: list[Note], path: str | None) -> list[str]:
        """音符に ID を付けて加える。path は、入力での音符の並びの場所とする。"""
        identifiers = []
        for number, values in enumerate(notes, 1):
            identifier = f"n{self.song['next_note']}"
            self.song["next_note"] += 1
            note = _ordered({**values, "id": identifier})
            track["notes"].append(note)
            self._notes[identifier] = (note, track)
            self._touch(identifier)
            label = f"{path}.{number}" if path else values["id"]
            self._labels[identifier] = self._labels.get(label, label)
            identifiers.append(identifier)
        return identifiers

    def _range(self, arguments: dict[str, Any]) -> tuple[int, int]:
        checker = self._checker()
        start = checker.value(_FROM, arguments["from"], "from")
        end = checker.value(_TO, arguments["to"], "to")
        checker.finish()
        if start >= end:
            message = "「from」は「to」より前にしてください。"
            raise _error("out_of_range", "from", message, value=start, allowed=[0, end - 1])
        return start, end

    def _targets(self, arguments: dict[str, Any]) -> list[tuple[Note, Track]]:
        """ids、または track と from、to で示された音符を返す。"""
        names = {name for name in ("ids", "track", "from", "to") if name in arguments}
        if names == {"track", "from", "to"}:
            track = self._track(arguments["track"], "track")
            return [(note, track) for note in _in_range(track, *self._range(arguments))]
        identifiers = arguments.get("ids")
        if names != {"ids"} or not isinstance(identifiers, list) or not identifiers:
            message = "対象は、「ids」の配列か、「track」「from」「to」の3つで指定してください。"
            raise _error("missing_field", "ids", message)
        missing = [
            str(item)[:100]
            for item in identifiers
            if not isinstance(item, str) or item not in self._notes
        ]
        if missing:
            message = _missing_note(missing[0])
            raise _error("unknown_reference", "ids", message, value=missing[:20])
        return [self._notes[identifier] for identifier in dict.fromkeys(identifiers)]

    def _touch(self, *names: str | None) -> None:
        for name in names:
            if name:
                self._touched[name] = self._number

    def _added(self, track: Track, identifiers: list[str]) -> None:
        entry = {"operation": self._number, "track": track["id"], "notes": identifiers}
        self.result.added.append(entry)

    def _removed(self, **details: Any) -> None:
        self.result.removed.append({"operation": self._number, **details})


def _ordered(note: Note) -> Note:
    """保存する順に項目を並べる。"""
    names = ("id", *NOTE_FIELDS, *PHRASE_FIELDS)
    return compact({name: note[name] for name in names if name in note})


def _transpose(note: Note, semitones: int) -> Note:
    """音符を移調する。滑り始める高さも、同じだけ動かす。"""
    note["pitch"] += semitones
    if "glide_from" in note:
        note["glide_from"] += semitones
    return note


def _in_range(track: Track, start: int, end: int) -> list[Note]:
    notes = [note for note in track["notes"] if start <= note["start"] < end]
    if not notes:
        message = f"トラック「{track['id']}」の {start}〜{end} tick で始まる音符がありません。"
        raise _error("unknown_reference", "from", message, value=[start, end])
    return sorted(notes, key=note_order)


def _check_arguments(operation: "Operation", arguments: dict[str, Any]) -> None:
    checker = Checker()
    checker.keys((*operation.required, *operation.optional), arguments, "")
    for name in operation.required:
        if name not in arguments:
            checker.report("missing_field", name, f"「{name}」が必要です。")
    checker.finish()


def _missing_note(identifier: Any) -> str:
    return (
        f"音符「{str(identifier)[:100]}」はありません。音符を作り直すと ID が変わります。"
        "rmm show --track で確かめてください。"
    )


def _error(code: str, path: str, message: str, **details: Any) -> ContentError:
    return ContentError([Issue(code, message, {"path": path, **details})])


@dataclass(frozen=True)
class Operation:
    """操作の定義。required と optional は、項目名と説明の組とする。"""

    handler: Callable[[_Editor, dict[str, Any]], None]
    description: str
    required: dict[str, str]
    optional: dict[str, str] = field(default_factory=dict)


_TARGETS = {
    "ids": "音符の ID の配列。ids か、track・from・to の3つのどちらかで対象を示す",
    "track": "トラックの ID",
    "from": "範囲の開始。この位置以降で始まる音符を含む",
    "to": "範囲の終了。この位置は含まない",
}

OPERATIONS = {
    "set": Operation(
        _Editor._set,
        "1つの項目を変える。テンポ、拍子、変化曲線は、全体を1つの値として置き換える",
        {"path": "場所。例: loop_start、melody.volume、n2.pitch", "value": "新しい値"},
    ),
    "unset": Operation(
        _Editor._unset, "1つの項目を初期値に戻す", {"path": "場所。必須の項目には使えない"}
    ),
    "add_track": Operation(
        _Editor._add_track,
        "トラックを追加する。項目は rmm info song に示す。notes に音符も一緒に書ける",
        {"track": "トラックのオブジェクト"},
        {"index": "表示順。1から数える。省略すると末尾"},
    ),
    "move_track": Operation(
        _Editor._move_track,
        "トラックの表示順を変える",
        {"id": "トラックの ID", "index": "新しい表示順。1から数える"},
    ),
    "remove_track": Operation(
        _Editor._remove_track, "トラックを音符ごと削除する", {"id": "トラックの ID"}
    ),
    "set_key": Operation(
        _Editor._set_key,
        "ドラムトラックの鍵に音色を割り当てる。割り当て済みなら、書いた項目だけを変える",
        {"track": "ドラムトラックの ID", "key": "鍵。ノート番号か音名"},
        {
            "tone": "音色 ID。新しい鍵では必須",
            "pitch": "鳴らす音高。初期値は A4",
            "volume": "鍵の音量。初期値は 1",
        },
    ),
    "remove_key": Operation(
        _Editor._remove_key,
        "ドラムトラックの鍵の割り当てを削除する。音符が残っていればエラー",
        {"track": "ドラムトラックの ID", "key": "鍵"},
    ),
    "add_notes": Operation(
        _Editor._add_notes,
        "音符を追加する。音符の ID はツールが付け、結果の added に入力順で返す",
        {"track": "トラックの ID", "notes": "音符の配列"},
    ),
    "replace_notes": Operation(
        _Editor._replace_notes,
        "トラックの音符をすべて置き換える。トラックの設定と変化曲線は変わらない。"
        "音符の ID は新しくなる。一部だけを直す場合は update_notes などを使う",
        {"track": "トラックの ID", "notes": "新しい音符の配列。空ならすべて削除する"},
    ),
    "update_notes": Operation(
        _Editor._update_notes,
        "音符ごとに、書いた項目だけを変える",
        {"notes": "id と、変える項目を持つオブジェクトの配列"},
    ),
    "move_notes": Operation(
        _Editor._move_notes,
        "音符をまとめて移動、移調する",
        {},
        {
            **_TARGETS,
            "ticks": "移動する量（tick）。負の値は前へ動かす",
            "semitones": "移調する量（半音）",
        },
    ),
    "copy_notes": Operation(
        _Editor._copy_notes,
        "範囲の音符を、別の位置やトラックへ複製する。元の音符は残る",
        {
            "track": "元のトラックの ID",
            "from": "範囲の開始",
            "to": "範囲の終了。この位置は含まない",
            "at": "最初に置く位置。from の位置がここに移る",
        },
        {
            "to_track": "複製先のトラックの ID。省略すると同じトラック",
            "semitones": "移調する量（半音）",
            "times": "繰り返しの回数。2回目以降は to − from ずつ後ろに置く。初期値は 1",
        },
    ),
    "remove_notes": Operation(_Editor._remove_notes, "音符を削除する", {}, dict(_TARGETS)),
    "set_velocity": Operation(
        _Editor._set_velocity,
        "音符の強さをまとめて変える。velocity、add、scale のうち1つを指定する。"
        "1〜127 に収め、収めた音符を limited に示す",
        {},
        {
            **_TARGETS,
            "velocity": "すべて同じ強さにする。1〜127",
            "add": "強さに足す値。負の値は弱くする",
            "scale": "強さに掛ける値。0.8 なら弱く、1.2 なら強くする",
        },
    ),
    "edit_curve": Operation(
        _Editor._edit_curve,
        "変化曲線の範囲の中だけを置き換える。範囲の外の値は変わらない。範囲の中では、最初の点より前と"
        "最後の点より後は、その点の値になる",
        {
            "path": "曲線の場所。例: melody.volume_curve、melody.duty_curve",
            "from": "範囲の開始",
            "to": "範囲の終了。この位置は含まず、ここで元の値に戻る。曲末なら戻さない",
            "points": "[位置, 値, つなぎ方] の配列。位置は範囲の中に限る。"
            "空なら範囲の点を消し、前後を直線で結ぶ",
        },
    ),
    "add_vibrato": Operation(
        _Editor._add_vibrato,
        "音程の曲線に、範囲の中だけの揺れを足す。繰り返すと重なるため、消すには edit_curve を使う",
        {
            "track": "トラックの ID",
            "from": "揺れの開始。音符の開始より遅らせると、伸ばした音の途中から揺れる",
            "to": "揺れの終了。普通は音符の終わり",
        },
        {
            "depth": "上下それぞれの深さ（半音）。初期値は 0.3",
            "period": "1往復の長さ（tick）。初期値は 160（130 BPM で約 0.15 秒）",
        },
    ),
    "add_slide": Operation(
        _Editor._add_slide,
        "音程の曲線に、範囲の中だけの滑りを足す。少なくとも一方の semitones を指定する",
        {"track": "トラックの ID", "from": "滑りの開始", "to": "滑りの終了。ここで元の音程に戻る"},
        {
            "from_semitones": "開始での音程の差（半音）。-2 なら、2半音下から滑り上がる。初期値は 0",
            "to_semitones": "終了での音程の差（半音）。-2 なら、2半音下へ滑り落ちる。初期値は 0",
        },
    ),
    "set_tone_name": Operation(
        _Editor._set_tone_name,
        "音色の表示名を変える。割り当てに使う音色 ID は変わらない",
        {"id": "音色 ID", "name": "表示名。日本語も使える。null は、音色 JSON の name に戻す"},
    ),
    "remove_tone": Operation(
        _Editor._remove_tone,
        "音色の登録を削除する。使用中ならエラー",
        {"id": "音色 ID"},
    ),
}
