"""曲を、標本の位置で表した音の並びにする。"""

import math
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from retro_music_master.song.document import Song, Track, song_end
from retro_music_master.song.fields import TIMBRES
from retro_music_master.song.phrase import Glide, glide_length, glides, phrases
from retro_music_master.song.timing import Tempos
from retro_music_master.synthesis.curve import SampledCurve

# 単音のトラックで、次の音が前の余韻を消す時間（秒）
_CUT_FADE = 0.002
A4 = 69


@dataclass(frozen=True)
class Segment:
    """レガートでつながる音の、1つの音符の部分。長さは標本数、offset は音の始まりからとする。"""

    offset: int
    pitch: int
    level: float
    # 滑る長さと、滑り始める高さ。高さがなければ滑らない
    glide: int
    source: int | None


@dataclass(frozen=True)
class Path:
    """滑りとレガートのある音の、高さと強さの移り変わり。"""

    segments: tuple[Segment, ...]
    # ループの2周目以降で、最初の音符が滑り始める高さ
    later: int | None

    @property
    def differs(self) -> bool:
        """1周目と2周目以降で、音が違うかを返す。"""
        first = self.segments[0]
        # 滑らないことは、自分の高さから滑ることと同じになる
        sources = (first.pitch if item is None else item for item in (first.source, self.later))
        return first.glide > 0 and len(set(sources)) > 1

    def pitches(self, count: int, later: bool) -> NDArray[np.float64]:
        """標本ごとの高さを、ノート番号で返す。"""
        result = np.empty(count)
        for number, segment in enumerate(self.segments):
            result[segment.offset :] = segment.pitch
            source = self.later if later and number == 0 else segment.source
            if segment.glide and source is not None:
                part = result[segment.offset : segment.offset + segment.glide]
                part += (source - segment.pitch) * (1 - np.arange(len(part)) / segment.glide)
        return result

    def levels(self, positions: NDArray[np.int64], fade: int) -> NDArray[np.float64]:
        """強さの違う音符どうしを、fade の長さで滑らかにつないだ値を返す。"""
        points, values = [0], [self.segments[0].level]
        for number, segment in enumerate(self.segments[1:], 1):
            following = self.segments[number + 1 :]
            limit = following[0].offset if following else segment.offset + fade
            points += (segment.offset, min(segment.offset + fade, limit))
            values += (values[-1], segment.level)
        return np.interp(positions, points, values)


@dataclass
class Line:
    """1つのトラックの、1周目の音の並び。開始順に並べ、位置は曲頭からの標本数とする。

    レガートでつながる音符は、1つの音とする。cuts は単音のトラックで次の音が始まる位置で、次の音がなければ -1 とする。
    """

    track: Track
    tones: list[str]
    pitches: list[int]
    levels: list[float]
    starts: NDArray[np.int64]
    lengths: NDArray[np.int64]
    ends: NDArray[np.int64]
    cuts: NDArray[np.int64]
    # ループ開始点以降の音が始まる番号。2周目以降は、ここから鳴らす
    looped: int
    # 最後の周では次の音がないため、最後の音だけが余韻まで鳴る
    last_end: int
    pitch_curve: SampledCurve
    volume_curve: SampledCurve
    pan_curve: SampledCurve
    vibrato_curve: SampledCurve
    # 音色が対応する音色の曲線。合成エンジンの項目名で示す
    timbres: dict[str, SampledCurve]
    # 滑りかレガートのある音だけの、音の番号から引く移り変わり
    paths: dict[int, Path]


@dataclass(frozen=True)
class Extension:
    """ループの継ぎ目を合わせるために後ろへずらす標本数と、その最も大きな原因。"""

    samples: int = 0
    cause: str | None = None
    track: str | None = None
    # 響きを足した効果
    effect: str | None = None


class Timeline:
    """曲全体の時間の流れ。

    passes は演奏する周の数で、None なら終わりなく繰り返す。ループのない曲は1周とする。
    releases には音色ごとの余韻の秒数、timbres にはトラックごとの使える音色の曲線を渡す。
    effects にはトラックごとの、最も響きの長い効果の名前と標本数を渡す。
    """

    def __init__(
        self,
        song: Song,
        releases: Mapping[str, float],
        sample_rate: int,
        passes: int | None = None,
        timbres: Mapping[str, Sequence[str]] | None = None,
        effects: Mapping[str, tuple[str | None, int]] | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        # トラックごとの、最も響きの長い効果と、その標本数
        self._effects = effects or {}
        self._tempos = Tempos(song["tempos"])
        end_tick = song_end(song)
        loop_tick = song["loop_start"]
        self.end = self.sample(end_tick)
        self.loops = loop_tick is not None
        self.loop_start = self.sample(loop_tick) if self.loops else 0
        self.loop_length = self.end - self.loop_start
        self.passes = passes if self.loops else 1
        self.fade = max(1, round(_CUT_FADE * sample_rate))
        tempo_ticks = [change["start"] for change in song["tempos"]]
        releases = {
            name: round(seconds * sample_rate) for name, seconds in releases.items()
        }

        def curve(points: list[Any]) -> SampledCurve:
            return SampledCurve(points, tempo_ticks, end_tick, self.sample)

        self.lines = [
            self._line(
                track, loop_tick, releases, curve, (timbres or {}).get(track["id"], ())
            )
            for track in song["tracks"]
        ]

    def sample(self, tick: int) -> int:
        return _round(self._tempos.seconds(tick) * self.sample_rate)

    def tick(self, sample: int) -> float:
        return self._tempos.tick(sample / self.sample_rate)

    def positions(self, start: int, count: int) -> NDArray[np.int64]:
        """演奏開始からの標本の並びを、曲の中の位置に直す。終わった後は曲末に留まる。"""
        times = np.arange(start, start + count)
        if start + count <= self.end:
            return times
        wrapped = self.loop_start + (times - self.loop_start) % self.loop_length
        result = np.where(times < self.end, times, wrapped)
        if self.passes is not None:
            result[times >= self.loop_start + self.passes * self.loop_length] = self.end
        return result

    def held(self, start: int, count: int) -> NDArray[np.int64]:
        """曲頭からの標本の並びを返す。曲末より後は、曲末に留める。

        曲末をまたぐ余韻に使う。ループの継ぎ目で、曲線の値が急に変わることを防ぐ。
        """
        return np.minimum(np.arange(start, start + count), self.end)

    def total(self) -> int:
        """余韻が終わるまでの標本数を返す。passes が決まっている場合に使える。"""
        assert self.passes is not None
        shift = (self.passes - 1) * self.loop_length
        ends = [self.end + shift]
        for line in self.lines:
            if len(line.starts):
                _, ring = self._effects.get(line.track["id"], (None, 0))
                if line.looped:
                    ends.append(int(line.ends[: line.looped].max()) + ring)
                if line.looped < len(line.starts):
                    last = max(int(line.ends[line.looped :].max()), line.last_end)
                    ends.append(last + shift + ring)
        return max(ends)

    def loop_shift(self) -> int:
        """ループの継ぎ目を合わせるために、ループの位置を後ろへずらす標本数を返す。"""
        return self.extension().samples

    def extension(self) -> Extension:
        """ずらす標本数を、原因とともに返す。"""
        found = Extension()
        for line in self.lines:
            name = line.track["id"]
            effect, ring = self._effects.get(name, (None, 0))
            for end, origin, cause in (
                (int(line.ends.max(initial=0)), self.end, "tail"),
                (int(line.ends[: line.looped].max(initial=0)), self.loop_start, "crossing"),
                (self._glide_end(line), self.loop_start, "glide"),
            ):
                # 当てはまる音がない場合は、響きも残らない
                samples = end + ring - origin if end else 0
                if samples > found.samples:
                    found = Extension(samples, cause, name, effect)
        return found

    def _glide_end(self, line: Line) -> int:
        """開始点の後の最初の音が、周によって違う高さから滑る場合に、その音の終わりを返す。"""
        path = line.paths.get(line.looped)
        return int(line.ends[line.looped]) if path and path.differs else 0

    def _line(
        self,
        track: Track,
        loop_tick: int | None,
        releases: dict[str, int],
        curve: Any,
        timbres: Sequence[str],
    ) -> Line:
        groups = phrases(track, loop_tick)
        # つながる音符は、最初の音符で代表する
        notes = [group[0] for group in groups]
        keys = {key["key"]: key for key in track.get("keys", ())}
        tones, pitches, levels = [], [], []
        for note in notes:
            key = keys.get(note["pitch"])
            tones.append(key["tone"] if key else track["tone"])
            pitches.append(key["pitch"] if key else note["pitch"])
            levels.append((note["velocity"] / 127 * (key["volume"] if key else 1)) ** 2)
        starts = np.array([self.sample(note["start"]) for note in notes], np.int64)
        lengths = np.array([self._length(group[0], group[-1]) for group in groups], np.int64)
        tails = np.array([releases.get(tone, 0) for tone in tones], np.int64)
        full = starts + lengths + tails
        looped = bisect_left(notes, loop_tick or 0, key=lambda note: note["start"])
        cuts = np.full(len(notes), -1, np.int64)
        if track["mode"] == "mono" and notes:
            cuts[:-1] = starts[1:]
            if self.loops and looped < len(notes):
                cuts[-1] = starts[looped] + self.loop_length
        ends = np.where(cuts >= 0, np.minimum(full, cuts + self.fade), full)
        return Line(
            track,
            tones,
            pitches,
            levels,
            starts,
            lengths,
            ends,
            cuts,
            looped,
            int(full[-1]) if notes else 0,
            curve(track.get("pitch_curve", [])),
            curve(track["volume_curve"]),
            curve(track["pan_curve"]),
            curve(track.get("vibrato_curve", [])),
            {TIMBRES[name]: curve(track[name]) for name in timbres},
            self._paths(track, groups, loop_tick),
        )

    def _paths(
        self, track: Track, groups: list[list[Any]], loop_tick: int | None
    ) -> dict[int, Path]:
        sources = glides(track, loop_tick)
        none = Glide(None, None)
        paths = {}
        for index, group in enumerate(groups):
            if len(group) == 1 and group[0]["id"] not in sources:
                continue
            segments = []
            for note in group:
                start = note["start"]
                segments.append(
                    Segment(
                        self._span(group[0]["start"], start),
                        note["pitch"],
                        (note["velocity"] / 127) ** 2,
                        self._span(start, start + glide_length(note)),
                        sources.get(note["id"], none).first,
                    )
                )
            paths[index] = Path(tuple(segments), sources.get(group[0]["id"], none).later)
        return paths

    def _length(self, first: Mapping[str, int], last: Mapping[str, int]) -> int:
        return max(1, self._span(first["start"], last["start"] + last["length"]))

    def _span(self, start: int, end: int) -> int:
        # 同じ長さの音は、始まる位置によらず同じ標本数にし、合成結果を再利用する
        return _round((self._tempos.seconds(end) - self._tempos.seconds(start)) * self.sample_rate)


def _round(value: float) -> int:
    # ちょうど半分になる値が、計算の誤差で揺れないようにする
    return math.floor(value + 0.5 + 1e-5)
