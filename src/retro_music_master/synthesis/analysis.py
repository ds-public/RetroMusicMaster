"""音を聴かずに曲を確かめるための分析。値の意味は documents/05-Commands.md に示す。"""

import math
from collections.abc import Collection, Mapping
from typing import Any

import numpy as np

from retro_music_master.issues import Issue
from retro_music_master.song.curve import value_at
from retro_music_master.song.document import Note, Song, Track, song_end
from retro_music_master.song.folder import Tone
from retro_music_master.song.pitch import note_name
from retro_music_master.song.timing import Meters, Tempos
from retro_music_master.synthesis.mixer import Mixer, clipping_warnings, decibels, safe_volume
from retro_music_master.synthesis.synthesizer import Synthesizer

MAXIMUM_BARS = 32
MAXIMUM_CLASHES = 50
# この長さ以上重なる半音を、ぶつかりとして示す（tick）
CLASH_LENGTH = 120

_SAMPLE_RATE = 44100
_BLOCK = 65536


def analyze_song(
    song: Song,
    tones: Mapping[str, Tone],
    start: int,
    end: int,
    tracks: Collection[str] | None = None,
    score_only: bool = False,
) -> tuple[dict[str, Any], list[Issue]]:
    """start から end までの分析結果と警告を返す。"""
    used = [track for track in song["tracks"] if tracks is None or track["id"] in tracks]
    meters = Meters(song["meters"])
    spans = _bar_spans(meters, start, end)
    shown = spans[:MAXIMUM_BARS]
    bars = _scores(used, tones, shown, meters)
    clashes = _clashes(song, used, tones, start, shown[-1][1])
    tempos = Tempos(song["tempos"])
    result: dict[str, Any] = {"duration": round(tempos.seconds(end) - tempos.seconds(start), 3)}
    warnings: list[Issue] = []
    if not score_only:
        mixer = Mixer(song, tones, Synthesizer(_SAMPLE_RATE))
        peak = _levels(mixer, {track["id"] for track in used}, spans, bars, end == song_end(song))
        result |= {
            "peak_db": decibels(peak),
            "clipping": peak > 1,
            "safe_volume": safe_volume(song["volume"], peak),
            "loop": _loop(mixer),
        }
        warnings = [*mixer.warnings(), *clipping_warnings(song["volume"], peak)]
    for bar in bars:
        # 音符も音もないトラックは省き、結果を短くする
        bar["tracks"] = {
            name: values
            for name, values in bar["tracks"].items()
            if values["notes"] or values.get("level_db") is not None
        }
    result |= {"bars": bars, "clashes": clashes[:MAXIMUM_CLASHES]}
    if len(clashes) > MAXIMUM_CLASHES:
        result["omitted_clashes"] = len(clashes) - MAXIMUM_CLASHES
    if song["loop_start"] is not None:
        result["loop_gaps"] = _loop_gaps(song, used)
    if len(spans) > len(shown):
        result["next_from"] = meters.text(shown[-1][1])
    return result, warnings


def _loop(mixer: Mixer) -> dict[str, Any] | None:
    """継ぎ目を合わせるために延ばす長さと、その最も大きな原因を返す。"""
    if not mixer.timeline.loops:
        return None
    found = mixer.timeline.extension()
    seconds = round(found.samples / _SAMPLE_RATE, 3)
    return {"extension": seconds, "cause": found.cause, "track": found.track, "effect": found.effect}


def _loop_gaps(song: Song, tracks: list[Track]) -> list[dict[str, Any]]:
    """曲末と、戻った位置とで値が違う変化曲線を返す。"""
    end = song_end(song)
    gaps = []
    for track in tracks:
        for name, curve in track.items():
            if not name.endswith("_curve") or not curve:
                continue
            last, first = (round(value_at(curve, tick, None), 4) for tick in (end, song["loop_start"]))
            if last != first:
                gaps.append({"path": f"{track['id']}.{name}", "end": last, "start": first})
    return gaps


def tone_level(tone: Tone) -> float | None:
    """音色ごとの音量の差を比べるため、C4 を最大の強さで 0.5 秒鳴らした実効値を返す。"""
    count = _SAMPLE_RATE // 2
    frequency = 440 * 2 ** ((60 - 69) / 12)
    digest = tone.entry["sha256"]
    wave = Synthesizer(_SAMPLE_RATE).wave(digest, tone.document["tone"], frequency, count)[:count]
    # 定位が中央の場合に、analyze の level_db と同じ値になるようにする
    return decibels(math.sqrt(float(wave @ wave) / count / 2))


def _bar_spans(meters: Meters, start: int, end: int) -> list[tuple[int, int]]:
    """範囲を小節線で区切る。途中から始まる小節は、その部分だけとする。"""
    spans = []
    while start < end:
        following = meters.bar_start(meters.locate(start)[0] + 1)
        spans.append((start, min(end, following)))
        start = following
    return spans


def _end(note: Note) -> int:
    return note["start"] + note["length"]


def _is_pitched(track: Track, tones: Mapping[str, Tone]) -> bool:
    if track["type"] == "drum":
        return False
    tone = tones.get(track["tone"])
    return tone is None or tone.document["pitch_mode"] != "unpitched"


def _scores(
    tracks: list[Track], tones: Mapping[str, Tone], spans: list[tuple[int, int]], meters: Meters
) -> list[dict[str, Any]]:
    """小節ごとの楽譜の値を返す。"""
    first, last = spans[0][0], spans[-1][1]
    # 長い曲でも速く調べられるよう、示す範囲で鳴る音符だけを残す
    notes = [
        [note for note in track["notes"] if note["start"] < last and _end(note) > first]
        for track in tracks
    ]
    return [_score(tracks, notes, tones, start, end, meters) for start, end in spans]


def _score(
    tracks: list[Track],
    notes: list[list[Note]],
    tones: Mapping[str, Tone],
    start: int,
    end: int,
    meters: Meters,
) -> dict[str, Any]:
    sounding = [
        note
        for track, items in zip(tracks, notes, strict=True)
        if _is_pitched(track, tones)
        for note in items
        if note["start"] < end and _end(note) > start
    ]
    beats = []
    for tick in meters.beats(start, end):
        pitches = {note["pitch"] for note in sounding if note["start"] <= tick < _end(note)}
        beats.append([note_name(pitch) for pitch in sorted(pitches)])
    values = {}
    for track, items in zip(tracks, notes, strict=True):
        pitches = [note["pitch"] for note in items if start <= note["start"] < end]
        values[track["id"]] = {
            "notes": len(pitches),
            "lowest": note_name(min(pitches)) if pitches else None,
            "highest": note_name(max(pitches)) if pitches else None,
        }
    return {"bar": meters.locate(start)[0], "beats": beats, "tracks": values}


def _clashes(
    song: Song, tracks: list[Track], tones: Mapping[str, Tone], start: int, end: int
) -> list[dict[str, Any]]:
    """半音違いの音符が、続けて重なっている場所を返す。"""
    meters = Meters(song["meters"])
    notes: list[tuple[Note, str]] = [
        (note, track["id"])
        for track in tracks
        if _is_pitched(track, tones)
        for note in track["notes"]
        if note["start"] < end and _end(note) > start
    ]
    notes.sort(key=lambda item: item[0]["start"])
    sounding: list[tuple[Note, str]] = []
    clashes = []
    for note, name in notes:
        begin = max(start, note["start"])
        sounding = [item for item in sounding if _end(item[0]) > begin]
        for other, other_name in sounding:
            if abs(other["pitch"] - note["pitch"]) != 1:
                continue
            finish = min(end, _end(note), _end(other))
            if finish - begin >= CLASH_LENGTH:
                pair = sorted([(other, other_name), (note, name)], key=lambda x: x[0]["pitch"])
                clashes.append(
                    {
                        "at": meters.text(begin),
                        "length": finish - begin,
                        "notes": [item["id"] for item, _ in pair],
                        "names": [note_name(item["pitch"]) for item, _ in pair],
                        "tracks": [track for _, track in pair],
                    }
                )
        sounding.append((note, name))
    return clashes


def _levels(
    mixer: Mixer,
    tracks: set[str],
    spans: list[tuple[int, int]],
    bars: list[dict[str, Any]],
    with_tail: bool,
) -> float:
    """小節ごとの音量を bars に加え、範囲全体の最大振幅を返す。"""
    timeline = mixer.timeline
    streams = {name: mixer.stream([name]) for name in tracks}
    sections = [(timeline.sample(start), timeline.sample(end)) for start, end in spans]
    if with_tail:
        # 書き出しと同じ最大振幅になるよう、ループの継ぎ目の後や余韻も調べる
        tail = timeline.loop_shift() if timeline.loops else timeline.total() - timeline.end
        sections.append((timeline.end, timeline.end + tail))
    peak = 0.0
    for number, (first, last) in enumerate(sections):
        energies = dict.fromkeys(tracks, 0.0)
        total = 0.0
        for begin in range(first, last, _BLOCK):
            count = min(_BLOCK, last - begin)
            output = np.zeros((2, count))
            for name, stream in streams.items():
                samples = stream.read(begin, count)
                assert samples is not None
                energies[name] += float(np.vdot(samples, samples))
                output += samples
            peak = max(peak, float(np.abs(output).max()))
            total += float(np.sum(output**2))
        if number < min(len(bars), len(spans)):
            size = 2 * (last - first)
            bars[number]["level_db"] = decibels(math.sqrt(total / size))
            for name, energy in energies.items():
                bars[number]["tracks"][name]["level_db"] = decibels(math.sqrt(energy / size))
    return peak
