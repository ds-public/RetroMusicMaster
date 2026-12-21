"""音の重ね合わせと、音量、定位の計算。"""

import math
from collections import OrderedDict
from collections.abc import Collection, Mapping
from typing import Any

import numpy as np
import retro_synth
from numpy.typing import NDArray
from retro_synth.fields import MAXIMUM_PITCH, MINIMUM_PITCH

from retro_music_master.issues import Issue
from retro_music_master.song.document import Song
from retro_music_master.song.expression import timbre_names
from retro_music_master.song.folder import Tone
from retro_music_master.synthesis.effects import effect_lengths, longest_effect
from retro_music_master.synthesis.stream import Stream
from retro_music_master.synthesis.synthesizer import Synthesizer
from retro_music_master.synthesis.timeline import A4, Line, Timeline

type Samples = NDArray[np.float64]

# 音符ごとに覚えておく波形の、合計の大きさの上限
_RECENT_BYTES = 128 * 1024 * 1024


def safe_volume(volume: float, peak: float) -> float | None:
    """音割れしている場合に、収まる全体音量の目安を返す。"""
    return math.floor(volume / math.sqrt(peak) * 100) / 100 if peak > 1 else None


def clipping_warnings(volume: float, peak: float) -> list[Issue]:
    limit = safe_volume(volume, peak)
    if limit is None:
        return []
    message = f"音割れしています。全体音量（volume）を {limit:g} 以下にすると収まります。"
    details = {"path": "volume", "value": volume, "allowed": [0, limit]}
    return [Issue("clipping", message, details)]


def decibels(amplitude: float) -> float | None:
    """振幅を、最大を 0 とするデシベルで返す。ほぼ無音なら None とする。"""
    return round(20 * math.log10(amplitude), 1) if amplitude > 1e-5 else None


class Mixer:
    """曲の任意の位置から、決まった長さの音を作る。

    同じ位置の音は、どこから計算しても、どの長さに区切っても同じになる。tones にない
    音色は無音とする。
    """

    def __init__(
        self,
        song: Song,
        tones: Mapping[str, Tone],
        synthesizer: Synthesizer,
        passes: int | None = None,
    ) -> None:
        self._volume = song["volume"]
        self._tones = tones
        self._synthesizer = synthesizer
        releases = {
            name: retro_synth.release_time(tone.document["tone"]) for name, tone in tones.items()
        }
        timbres = {
            track["id"]: timbre_names(track, tones.get(track["tone"]))
            for track in song["tracks"]
            if track["type"] != "drum"
        }
        lengths = effect_lengths(song, synthesizer.sample_rate)
        effects = {track["id"]: longest_effect(track, lengths) for track in song["tracks"]}
        self.timeline = Timeline(
            song, releases, synthesizer.sample_rate, passes, timbres, effects
        )
        self._song = song
        # 続きを速く読めるよう、最後に使った読み方を残す
        self._last: tuple[Collection[str] | None, Stream] | None = None
        self._limited: set[str] = set()
        # 最近使った音の波形。トラック、音の番号、2周目以降だけの違いがある音かで引く
        self._recent: OrderedDict[tuple[str, int, bool], NDArray[np.float32]] = OrderedDict()
        self._recent_bytes = 0

    def render(self, start: int, count: int, tracks: Collection[str] | None = None) -> Samples:
        """左右の音を、標本ごとの行で返す。tracks を渡すと、そのトラックだけを鳴らす。"""
        if self._last is None or self._last[0] != tracks:
            self._last = tracks, self.stream(tracks)
        samples = self._last[1].read(start, count)
        assert samples is not None
        return samples.T

    def stream(self, tracks: Collection[str] | None = None) -> Stream:
        """効果を含む音を、続けて読めるようにして返す。離れた位置を交互に読む場合は分ける。"""
        lines = [
            line for line in self.timeline.lines if tracks is None or line.track["id"] in tracks
        ]
        return Stream(self._song, self.timeline, lines, self._dry)

    def _dry(self, line: Line, start: int, count: int) -> Samples:
        """1つのトラックの、効果を掛ける前の左右の音を2行で返す。"""
        timeline = self.timeline
        output = np.zeros((2, count))
        if not len(line.starts):
            return output
        # 音量と定位が変わる場合は、周ごとに分けて掛ける。曲末をまたぐ余韻が、戻った位置の
        # 値に変わらないようにするためである
        shaped = bool(line.volume_curve or line.pan_curve)
        mono = np.zeros(count)
        stop = start + count
        length = timeline.loop_length
        longest = int((line.ends - line.starts).max())
        longest = max(longest, line.last_end - int(line.starts[-1]))
        first = max(0, (start - timeline.end - longest) // length)
        last = max(0, (stop - 1 - timeline.loop_start) // length)
        if timeline.passes is not None:
            last = min(last, timeline.passes - 1)
        for number in range(first, last + 1):
            shift = number * length
            ends = line.ends
            final = number + 1 == timeline.passes
            if final:
                ends = ends.copy()
                ends[-1] = line.last_end
            begin = line.looped if number else 0
            sounding = (line.starts[begin:] + shift < stop) & (ends[begin:] + shift > start)
            found = np.flatnonzero(sounding) + begin
            for index in found:
                cut = -1 if final and index == len(ends) - 1 else int(line.cuts[index])
                self._add(mono, line, int(index), shift, cut, int(ends[index]), start)
            if shaped and len(found):
                self._place(output, mono, line, timeline.held(start - shift, count))
                mono[:] = 0
        if not shaped:
            level = self._level(line)
            for channel, gain in zip(output, _pan(line.track["pan"]), strict=True):
                np.multiply(mono, level * gain, out=channel)
        return output

    def warnings(self) -> list[Issue]:
        """これまでに計算した範囲で見つかった警告を返す。"""
        return [
            Issue(
                "pitch_limited",
                f"トラック「{name}」の音程の変化で、音が 20 Hz を下回ります。20 Hz で鳴らします。",
                {"path": f"{name}.pitch_curve"},
            )
            for name in sorted(self._limited)
        ]

    def _level(self, line: Line) -> float:
        return (self._volume * line.track["volume"]) ** 2

    def _place(
        self, output: Samples, mono: Samples, line: Line, positions: NDArray[np.int64]
    ) -> None:
        """変化する音量と定位を掛けて加える。"""
        samples = mono * self._level(line)
        if line.volume_curve:
            samples *= line.volume_curve.at(positions) ** 2
        pan = line.track["pan"]
        if line.pan_curve:
            pan = np.clip(pan + line.pan_curve.at(positions), -1, 1)
        for channel, gain in zip(output, _pan(pan), strict=True):
            channel += samples * gain

    def _add(
        self, output: Samples, line: Line, index: int, shift: int, cut: int, end: int, start: int
    ) -> None:
        """1つの音のうち、出力の範囲に入る部分を加える。"""
        wave = self._wave(line, index, shift > 0)
        if wave is None:
            return
        offset = int(line.starts[index]) + shift - start
        first = max(0, -offset)
        last = min(len(wave), end - int(line.starts[index]), len(output) - offset)
        if first >= last:
            return
        level: float | Samples = line.levels[index]
        path = line.paths.get(index)
        if path and len(path.segments) > 1:
            level = path.levels(np.arange(first, last), self.timeline.fade)
        part = wave[first:last] * level
        fade = cut - int(line.starts[index])
        if cut >= 0 and last > fade:
            times = np.arange(first, last) - fade
            part *= 1 - np.clip((times + 1) / self.timeline.fade, 0, 1)
        output[offset + first : offset + last] += part

    def _wave(self, line: Line, index: int, later: bool) -> NDArray[np.float32] | None:
        """1つの音の波形を返す。

        高さや音色が変わる音は、同じ波形かを調べるだけでも時間がかかる。続けて読むたびに
        調べ直さないよう、最近使った音は音符ごとに覚える。
        """
        key = line.track["id"], index, later and index == line.looped
        if key in self._recent:
            self._recent.move_to_end(key)
            return self._recent[key]
        wave = self._synthesized(line, index, later)
        if wave is not None:
            self._recent[key] = wave
            self._recent_bytes += wave.nbytes
            while self._recent_bytes > _RECENT_BYTES and len(self._recent) > 1:
                self._recent_bytes -= self._recent.popitem(last=False)[1].nbytes
        return wave

    def _synthesized(self, line: Line, index: int, later: bool) -> NDArray[np.float32] | None:
        tone = self._tones.get(line.tones[index])
        if tone is None:
            return None
        settings = tone.document["tone"]
        length = int(line.lengths[index])
        positions = None
        path = line.paths.get(index)
        if path or line.pitch_curve or line.vibrato_curve or line.timbres:
            release = round(retro_synth.release_time(settings) * self._synthesizer.sample_rate)
            positions = self.timeline.held(int(line.starts[index]), length + release)
        frequency: float | Samples = 440.0
        # 音高のない音色は、どの鍵でも同じ音になる
        if tone.document["pitch_mode"] != "unpitched":
            if positions is None:
                frequency = 440 * 2 ** ((line.pitches[index] - A4) / 12)
            else:
                pitch: float | Samples = line.pitches[index]
                if path:
                    pitch = path.pitches(len(positions), later and index == line.looped)
                frequency = self._bent(line, pitch, positions)
        overrides = {}
        if positions is not None:
            overrides = {name: _simple(curve.at(positions)) for name, curve in line.timbres.items()}
        return self._synthesizer.wave(
            tone.entry["sha256"], settings, frequency, length, overrides
        )

    def _bent(
        self, line: Line, pitch: float | Samples, positions: NDArray[np.int64]
    ) -> float | Samples:
        """ノート番号に、音程の曲線とビブラートを足した周波数を返す。"""
        semitones = np.zeros(len(positions))
        if line.pitch_curve:
            semitones += line.pitch_curve.at(positions)
        if line.vibrato_curve:
            semitones += line.vibrato_curve.at(positions) * self._vibrato(line, len(positions))
        values = 440 * 2 ** ((pitch - A4 + semitones) / 12)
        if values.min() < MINIMUM_PITCH:
            self._limited.add(line.track["id"])
        return _simple(np.clip(values, MINIMUM_PITCH, MAXIMUM_PITCH))

    def _vibrato(self, line: Line, count: int) -> Samples:
        """−1～1 の揺れを返す。どの周でも同じ音になるよう、音符ごとに最初から始める。"""
        times = np.arange(count) / self._synthesizer.sample_rate - line.track["vibrato_delay"]
        return np.sin(2 * np.pi * line.track["vibrato_rate"] * np.maximum(times, 0))


def _pan(value: Any) -> tuple[Any, Any]:
    """左右に掛ける値を返す。"""
    angle = (value + 1) * math.pi / 4
    return np.cos(angle), np.sin(angle)


def _simple(values: Samples) -> float | Samples:
    """一定の値なら1つの数にし、合成結果を再利用しやすくする。"""
    return float(values[0]) if values[0] == values.min() == values.max() else values
