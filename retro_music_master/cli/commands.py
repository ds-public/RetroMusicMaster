"""コマンドごとの処理。結果の項目は documents/05-Commands.md に示す。"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from retro_music_master import work
from retro_music_master.cli.info import describe
from retro_music_master.cli.result import ArgumentError
from retro_music_master.issues import ContentError, Issue, LibraryError
from retro_music_master.json_text import parse
from retro_music_master.output.audio import (
    DEFAULT_FADE,
    MAXIMUM_FADE,
    MAXIMUM_LOOPS,
    Preview,
    Recording,
    measure,
    missing_tones,
    save_ogg,
    save_wav,
)
from retro_music_master.output.midi import create_midi, save_midi
from retro_music_master.output.ogg import DEFAULT_QUALITY
from retro_music_master.song.document import (
    Checker,
    Note,
    Song,
    Track,
    find,
    new_song,
    song_end,
    suggestion,
)
from retro_music_master.song.expression import (
    expression_warnings,
    timbre_values,
    uses_expression,
    uses_timbre,
)
from retro_music_master.song.fields import EFFECTS
from retro_music_master.song.folder import (
    SONG_EXTENSION,
    Change,
    Tone,
    clean_song,
    create_song,
    engine_warnings,
    import_tone,
    load_song,
    load_tones,
    tone_names,
    update_song,
    with_tone,
)
from retro_music_master.song.operations import Edited, apply_operations
from retro_music_master.song.paths import locate
from retro_music_master.song.patterns import Placed, load_patterns, place_pattern
from retro_music_master.song.tone import tone_name
from retro_music_master.song.pitch import note_name
from retro_music_master.song.timing import Meters, Tempos
from retro_music_master.storage import check_destination, read_bytes
from retro_music_master.synthesis.analysis import analyze_song, tone_level
from retro_music_master.synthesis.mixer import decibels

type Outcome = tuple[dict[str, Any], list[Issue]]

# JSON として読める内容でも、文字列として扱う項目
_TEXT_NAMES = ("name", "memo")


def create(options: argparse.Namespace) -> Outcome:
    path = _song_path(options.file)
    name = path.name[: -len(SONG_EXTENSION)] if options.name is None else options.name
    song = create_song(path, new_song(name), (), options.dry_run)
    return {**_saved(path, song, options), "name": song["name"]}, []


def show(options: argparse.Namespace) -> Outcome:
    path = _song_path(options.file)
    filters = (options.track, options.start, options.end)
    if options.target is not None and filters != (None, None, None):
        raise ArgumentError("--target は、--track、--from、--to と一緒に使えません。")
    song = load_song(path)
    head = {"file": str(path), "revision": song["revision"]}
    if options.target is not None:
        return {**head, "target": options.target, "value": _target(song, options.target)}, []
    meters = Meters(song["meters"])
    start, end = _range(song, options.start, options.end)
    tones, warnings = load_tones(path, song)
    result = {**head, **_song_summary(song, meters), "tones": _tone_list(song, tones)}
    if filters == (None, None, None):
        result["tracks"] = [_track_summary(track) for track in song["tracks"]]
    else:
        result |= {"range": [start, end], "range_at": _range_at(song, start, end)}
        result["tracks"] = [
            _track_detail(track, meters, start, end)
            for track in _selected_tracks(song, options.track)
        ]
    return result, [*engine_warnings(song), *warnings]


def check(options: argparse.Namespace) -> Outcome:
    path = _song_path(options.file)
    song = load_song(path)
    tones, warnings = load_tones(path, song)
    for identifier, tone in tones.items():
        warnings.extend(_pitch_warnings(identifier, tone.document))
    warnings.extend(expression_warnings(song, tones))
    result = {
        "file": str(path),
        "revision": song["revision"],
        "duration": _duration(song),
        "tone_count": len(song["tones"]),
        "track_count": len(song["tracks"]),
        "note_count": sum(len(track["notes"]) for track in song["tracks"]),
    }
    return result, [*engine_warnings(song), *warnings]


def import_tone_file(options: argparse.Namespace) -> Outcome:
    path = _song_path(options.file)
    tones = [import_tone(name, source) for name, source in _tone_sources(options)]
    warnings: list[Issue] = []

    def change(song: Song) -> Change:
        warnings.extend(engine_warnings(song))
        issues = []
        names = [item["id"] for item in song["tones"]]
        for tone in tones:
            name = tone.entry["id"]
            if name in names and not options.replace:
                message = (
                    f"音色「{name}」は登録済みです。差し替える場合は --replace を指定してください。"
                )
                issues.append(Issue("duplicate_id", message, {"value": name}))
            elif name not in names and options.replace:
                message = f"音色「{name}」は登録されていないため、差し替えられません。"
                details = {"value": name, **suggestion(name, names)}
                issues.append(Issue("unknown_reference", message, details))
        if issues:
            raise ContentError(issues)
        for tone in tones:
            song = with_tone(song, tone)
        return Change(song, tuple(tones))

    song = update_song(path, options.revision, change, options.dry_run)
    names = tone_names(song, {tone.entry["id"]: tone for tone in tones})
    result = {
        **_saved(path, song, options),
        "tones": [
            {
                **_tone_summary(tone.entry, tone, names[tone.entry["id"]]),
                "level_db": tone_level(tone),
            }
            for tone in tones
        ],
        "replaced": options.replace,
    }
    for tone in tones:
        warnings.extend(_pitch_warnings(tone.entry["id"], tone.document))
    return result, warnings


def _tone_sources(options: argparse.Namespace) -> list[tuple[str, Path]]:
    """登録する音色の ID とファイルの組を返す。ID を省いた場合は、ファイル名から決める。"""
    sources = [Path(name) for name in options.input]
    names = options.id or [tone_name(source) for source in sources]
    if len(names) != len(sources):
        raise ArgumentError(
            f"--id（{len(names)} 個）と --input（{len(sources)} 個）の数を揃えてください。"
            "--id をすべて省くと、ファイル名を使います。"
        )
    checker = Checker()
    for name in names:
        checker.identifier(name, "id", track=False)
    if checker.issues:
        hint = "" if options.id else "ファイル名を ID に使えないため、--id を指定してください。"
        raise ArgumentError(hint + checker.issues[0].message)
    repeated = next((name for name in names if names.count(name) > 1), None)
    if repeated:
        raise ArgumentError(f"音色 ID「{repeated}」を 2 回以上指定しています。")
    return list(zip(names, sources, strict=True))


def edit(options: argparse.Namespace) -> Outcome:
    path = _song_path(options.file)
    if bool(options.set) == (options.operations is not None):
        raise ArgumentError("--set と --operations のどちらか一方を指定してください。")
    if options.set:
        operations = [_assignment(text) for text in options.set]
    else:
        operations = _read_operations(options.operations)
    warnings: list[Issue] = []
    edited: list[Edited] = []

    def change(song: Song) -> Change:
        warnings.extend(engine_warnings(song))
        tones = load_tones(path, song)[0] if uses_timbre(operations) else {}
        edited.append(apply_operations(song, operations, tones))
        changed = edited[0].song
        if uses_expression(changed):
            warnings.extend(expression_warnings(changed, tones or load_tones(path, changed)[0]))
        return Change(changed)

    song = update_song(path, options.revision, change, options.dry_run)
    result = {
        **_saved(path, song, options),
        "changed": edited[0].changed,
        "added": edited[0].added,
        "removed": edited[0].removed,
    }
    return result, warnings


def add_pattern(options: argparse.Namespace) -> Outcome:
    path = _song_path(options.file)
    if options.replace and options.track is None:
        raise ArgumentError("--replace は、--track と一緒に指定してください。")
    patterns, broken = load_patterns(options.source)
    names = [pattern.id for pattern in patterns]
    if options.pattern not in names:
        message = f"{options.source} に、パターン「{options.pattern}」はありません。rmm info patterns で確かめてください。"
        details = {"value": options.pattern, **suggestion(options.pattern, names)}
        raise ContentError([Issue("unknown_reference", message, details), *broken])
    pattern = patterns[names.index(options.pattern)]
    warnings: list[Issue] = []
    placed: list[Placed] = []
    edited: list[Edited] = []

    def change(song: Song) -> Change:
        warnings.extend(engine_warnings(song))
        tones = load_tones(path, song)[0]
        result = place_pattern(
            song, tones, pattern, options.bar, options.bars, options.track, options.replace
        )
        for tone in result.tones:
            song = with_tone(song, tone)
            tones[tone.entry["id"]] = tone
        placed.append(result)
        edited.append(apply_operations(song, result.operations, tones))
        return Change(edited[0].song, result.tones)

    song = update_song(path, options.revision, change, options.dry_run)
    start, end = placed[0].start, placed[0].end
    result = {
        **_saved(path, song, options),
        "pattern": pattern.id,
        "track": placed[0].track,
        "range": [start, end],
        "range_at": _range_at(song, start, end),
        "note_count": placed[0].count,
        "tones": [tone.entry["id"] for tone in placed[0].tones],
        "removed": edited[0].removed,
    }
    return result, warnings


def analyze(options: argparse.Namespace) -> Outcome:
    path = _song_path(options.file)
    song = load_song(path)
    start, end = _range(song, options.start, options.end)
    if end > song_end(song):
        raise ArgumentError(f"--to は、曲末（{_place(song, song_end(song))}）までにしてください。")
    tracks = _track_names(song, options.track)
    tones, missing = load_tones(path, song)
    result, warnings = analyze_song(song, tones, start, end, tracks, options.score_only)
    head = {
        "file": str(path),
        "revision": song["revision"],
        "range": [start, end],
        "range_at": _range_at(song, start, end),
    }
    ignored = expression_warnings(song, tones, tracks)
    return {**head, **result}, [*engine_warnings(song), *missing, *ignored, *warnings]


def info(options: argparse.Namespace) -> Outcome:
    warnings: list[Issue] = []
    return describe(options.topic, warnings), warnings


def render(options: argparse.Namespace) -> Outcome:
    path = _song_path(options.file)
    output = _audio_path(options.output)
    is_ogg = output.suffix.lower() == ".ogg"
    if options.quality is not None and not is_ogg:
        raise ArgumentError("--quality は、出力先が .ogg の場合だけ指定できます。")
    quality = DEFAULT_QUALITY if options.quality is None else options.quality
    preview = _preview(options)
    song = load_song(path)
    tones, missing = load_tones(path, song)
    tracks = _track_names(song, options.track)
    errors = missing_tones(song, missing, tracks)
    if errors:
        raise ContentError(errors)
    recording = Recording(song, tones, options.rate, preview, tracks)
    if is_ogg:
        save_ogg(output, recording, quality, options.force, options.dry_run)
    elif options.dry_run:
        check_destination(output, options.force)
        measure(recording)
    else:
        save_wav(output, recording, options.force)
    result = {
        "file": str(output),
        "saved": not options.dry_run,
        "sample_rate": recording.sample_rate,
        **({"quality": quality} if is_ogg else {}),
        "duration": round(recording.duration, 3),
        "peak_db": decibels(recording.final_peak),
        "clipping": recording.clipping,
        "safe_volume": recording.safe_volume,
        "loop": _loop(recording),
    }
    ignored = expression_warnings(song, tones, tracks)
    return result, [*engine_warnings(song), *missing, *ignored, *recording.warnings()]


def export_midi(options: argparse.Namespace) -> Outcome:
    path = _song_path(options.file)
    output = Path(options.output)
    if not output.suffix:
        output = output.with_name(output.name + ".mid")
    if output.suffix.lower() != ".mid":
        raise ArgumentError(f"MIDI ファイルの拡張子は .mid にしてください: {options.output}")
    song = load_song(path)
    tones, missing = load_tones(path, song)
    check_destination(output, options.force)
    midi = create_midi(song, tones, _track_names(song, options.track))
    if not options.dry_run:
        save_midi(output, song, midi, options.force)
    result = {
        "file": str(output),
        "saved": not options.dry_run,
        "duration": _duration(song),
        "loop": midi.loops,
        "tracks": [
            {
                "id": track.identifier,
                "channel": track.channel,
                "midi_program": track.program,
                "note_count": len(track.notes),
            }
            for track in midi.tracks
        ],
    }
    return result, [*missing, *midi.warnings]


def copy(options: argparse.Namespace) -> Outcome:
    source = _song_path(options.file)
    destination = _song_path(options.output)
    song = load_song(source)
    # 壊れた音色は複製できない。曲は複製し、差し替えられるように登録を残す
    available, warnings = load_tones(source, song)
    tones = tuple(available.values())
    copied = create_song(destination, song, tones, options.dry_run)
    result = {
        **_saved(destination, copied, options),
        "source": str(source),
        "tones": [tone.entry["file"] for tone in tones],
    }
    return result, [*engine_warnings(song), *warnings]


def clean(options: argparse.Namespace) -> Outcome:
    path = _song_path(options.file)
    removed = clean_song(path, options.revision, options.dry_run)
    result = {
        "file": str(path),
        "revision": options.revision,
        "saved": not options.dry_run,
        "removed": removed,
    }
    return result, []


def gui(options: argparse.Namespace) -> Outcome:
    """画面を別のプロセスで起動し、表示できた時点で戻る。"""
    command = [_window_python(), "-I", "-X", "utf8", "-m", "retro_music_master.gui"]
    if options.file:
        path = _song_path(options.file).absolute()
        load_song(path)
        command.append(str(path))
    flags = 0
    if sys.platform == "win32":
        # コマンドを実行した端末を閉じても、画面が残るようにする
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        start_new_session=sys.platform != "win32",
    )
    assert process.stdout is not None
    with process.stdout as output:
        line = output.readline()
    status = json.loads(line) if line.strip() else {"code": "internal_error"}
    if status["code"] == "library_missing":
        raise LibraryError([Issue("library_missing", status["message"])])
    if status["code"] != "ready":
        raise RuntimeError(status.get("message") or "画面を起動できませんでした。")
    return {"file": options.file, "started": True}, []


def work_status(options: argparse.Namespace) -> Outcome:
    if options.action == "end":
        if options.text is not None:
            raise ArgumentError("work end には、内容を指定できません。")
        return {"state": work.State.IDLE.value, "ended": work.end()}, []
    text = " ".join((options.text or "").split())
    if not 1 <= len(text) <= work.MAXIMUM_TEXT:
        raise ArgumentError(
            f"画面に示す作業の内容を、{work.MAXIMUM_TEXT} 文字以内で指定してください。"
        )
    current = work.begin(text) if options.action == "begin" else work.note(text)
    return {"state": current.state.value, "text": current.text}, []


def _window_python() -> str:
    """Windows では、黒い画面が開かない Python を使う。"""
    path = Path(sys.executable).with_name("pythonw.exe")
    return str(path) if path.exists() else sys.executable


def _song_path(text: str) -> Path:
    path = Path(text)
    if not path.name.endswith(SONG_EXTENSION) or path.name == SONG_EXTENSION:
        raise ArgumentError(f"曲には、名前{SONG_EXTENSION} のファイルを指定してください: {text}")
    return path


def _audio_path(text: str) -> Path:
    path = Path(text)
    if not path.suffix:
        path = path.with_name(path.name + ".wav")
    if path.suffix.lower() not in (".wav", ".ogg"):
        raise ArgumentError(f"音声ファイルの拡張子は .wav か .ogg にしてください: {text}")
    return path


def _preview(options: argparse.Namespace) -> Preview | None:
    if options.loops is None:
        if options.fade is not None:
            raise ArgumentError("--fade は、--loops と一緒に指定してください。")
        return None
    if not 1 <= options.loops <= MAXIMUM_LOOPS:
        raise ArgumentError(f"--loops は 1〜{MAXIMUM_LOOPS} の範囲で指定してください。")
    fade = DEFAULT_FADE if options.fade is None else options.fade
    if not 0 <= fade <= MAXIMUM_FADE:
        raise ArgumentError(f"--fade は 0〜{MAXIMUM_FADE} 秒の範囲で指定してください。")
    return Preview(options.loops, fade)


def _loop(recording: Recording) -> dict[str, Any] | None:
    loop, rate = recording.loop, recording.sample_rate
    if loop is None:
        return None
    return {
        "start": loop.start,
        "length": loop.length,
        "start_seconds": round(loop.start / rate, 3),
        "length_seconds": round(loop.length / rate, 3),
    }


def _saved(path: Path, song: Song, options: argparse.Namespace) -> dict[str, Any]:
    return {"file": str(path), "revision": song["revision"], "saved": not options.dry_run}


def _assignment(text: str) -> dict[str, Any]:
    path, separator, value = text.partition("=")
    if not separator or not path:
        raise ArgumentError(f"--set は <場所>=<値> の形で指定してください: {text}")
    # 「.8」のような、JSON にない数値の書き方も認める
    value = re.sub(r"^(-?)\.(?=\d)", r"\g<1>0.", value)
    try:
        converted = json.loads(value)
    except (ValueError, RecursionError):
        converted = value
    if path.rpartition(".")[2] in _TEXT_NAMES and not isinstance(converted, str):
        converted = value
    return {"op": "set", "path": path, "value": converted}


def _read_operations(name: str) -> Any:
    content = sys.stdin.buffer.read() if name == "-" else read_bytes(Path(name))
    try:
        document = parse(content)
        checker = Checker()
        if not isinstance(document, dict):
            message = '操作のファイルは { "operations": [ ... ] } の形で書いてください。'
            checker.report("invalid_type", "operations", message)
        elif checker.keys(("operations",), document, "") and "operations" not in document:
            checker.report("missing_field", "operations", "「operations」が必要です。")
        checker.finish()
    except ContentError as error:
        for issue in error.issues:
            issue.details.setdefault("file", name)
        raise
    return document["operations"]


def _range(song: Song, start: str | None, end: str | None) -> tuple[int, int]:
    """--from と --to を tick にする。省略した側は曲の端とする。"""
    meters = Meters(song["meters"])
    values = []
    for option, text, default in (("--from", start, 0), ("--to", end, song_end(song))):
        if text is None:
            values.append(default)
            continue
        try:
            # 長すぎる数字を、整数に直す前に除く
            number = text.isascii() and text.isdigit() and len(text) < 10
            values.append(int(text) if number else meters.parse(text))
        except ValueError as error:
            raise ArgumentError(f"{option} に誤りがあります: {error}") from error
    if values[0] >= values[1]:
        raise ArgumentError(
            f"範囲の開始（{_place(song, values[0])}）は、"
            f"終了（{_place(song, values[1])}）より前にしてください。"
        )
    return values[0], values[1]


def _place(song: Song, tick: int) -> str:
    return f"{Meters(song['meters']).text(tick)}、{tick} tick"


def _range_at(song: Song, start: int, end: int) -> list[str]:
    """数字だけの位置を小節番号と間違えたときに気付けるよう、小節・拍でも示す。"""
    meters = Meters(song["meters"])
    return [meters.text(start), meters.text(end)]


def _selected_tracks(song: Song, identifier: str | None) -> list[Track]:
    if identifier is None:
        return song["tracks"]
    track = find(song["tracks"], identifier)
    if track is None:
        names = [item["id"] for item in song["tracks"]]
        message = f"トラック「{identifier}」はありません。"
        details = {"value": identifier, **suggestion(identifier, names)}
        raise ContentError([Issue("unknown_reference", message, details)])
    return [track]


def _track_names(song: Song, names: list[str] | None) -> list[str] | None:
    """--track の指定を確かめる。省略された場合は、すべてを表す None とする。"""
    return [_selected_tracks(song, name)[0]["id"] for name in names] if names else None


def _target(song: Song, path: str) -> Any:
    place = locate(song, path)
    value = place.value
    if place.owner is place.track:
        meters = Meters(song["meters"])
        if not place.name:
            return {**value, "notes": [_note(note, meters) for note in value["notes"]]}
        if place.name == "notes":
            return [_note(note, meters) for note in value]
    elif place.track and not place.name:
        return {**_note(value, Meters(song["meters"])), "track": place.track["id"]}
    return value


def _song_summary(song: Song, meters: Meters) -> dict[str, Any]:
    end = song_end(song)
    names = ("engine_version", "name", "memo", "volume", "length", "maximum_minutes", "loop_start")
    names += tuple(f"{name}_settings" for name in EFFECTS)
    return {
        **{name: song[name] for name in names},
        "end": end,
        "end_at": meters.text(end),
        "duration": _duration(song),
        "tempos": [{**item, "at": meters.text(item["start"])} for item in song["tempos"]],
        "meters": [{**item, "at": meters.text(item["start"])} for item in song["meters"]],
    }


def _duration(song: Song) -> float:
    return round(Tempos(song["tempos"]).seconds(song_end(song)), 3)


def _tone_list(song: Song, tones: dict[str, Tone]) -> list[dict[str, Any]]:
    names = tone_names(song, tones)
    return [
        _tone_summary(entry, tones.get(entry["id"]), names[entry["id"]]) for entry in song["tones"]
    ]


def _tone_summary(entry: dict[str, str], tone: Tone | None, name: str) -> dict[str, Any]:
    summary: dict[str, Any] = {"id": entry["id"], "name": name, "file": entry["file"]}
    if tone is None:
        return {**summary, "available": False}
    document = tone.document
    return {
        **summary,
        "available": True,
        "memo": document.get("memo", ""),
        "source": document["tone"]["source"],
        "pitch_mode": document["pitch_mode"],
        # 使える音色の曲線と、その元の値
        "timbre": timbre_values(tone),
    }


def _track_summary(track: Track) -> dict[str, Any]:
    """音符と変化曲線を、数だけにする。"""
    summary = {}
    for name, value in track.items():
        if name == "notes":
            summary["note_count"] = len(value)
        elif name.endswith("_curve"):
            summary[f"{name}_points"] = len(value)
        else:
            summary[name] = value
    return summary


def _track_detail(track: Track, meters: Meters, start: int, end: int) -> dict[str, Any]:
    notes = [_note(note, meters) for note in track["notes"] if start <= note["start"] < end]
    return {**track, "notes": notes}


def _note(note: Note, meters: Meters) -> dict[str, Any]:
    return {**note, "at": meters.text(note["start"]), "note": note_name(note["pitch"])}


def _pitch_warnings(identifier: str, document: dict[str, Any]) -> list[Issue]:
    if document["pitch_mode"] != "unknown":
        return []
    message = (
        f"音色「{identifier}」は元の音高が分かりません。A4 で元の速さで鳴らすため、"
        "音階がずれる可能性があります。"
    )
    return [Issue("unknown_pitch", message, {"path": f"tones.{identifier}"})]
