"""試聴する音を用意し、再生機器へ渡す。動作は documents/06-GUI.md に示す。

音は別のスレッドで少し先まで作っておく。トラックごとに分けて持ち、再生機器へ渡す直前に
混ぜるため、消音と単独再生はすぐに反映できる。画面のライブラリには依存しない。
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace

import numpy as np
import retro_synth
from numpy.typing import NDArray

from retro_music_master.output.audio import to_pcm16
from retro_music_master.song.document import Song, find
from retro_music_master.song.folder import Tone
from retro_music_master.synthesis.mixer import Mixer
from retro_music_master.synthesis.stream import Stream
from retro_music_master.synthesis.synthesizer import Synthesizer

type Samples = NDArray[np.float32]
type Mask = tuple[frozenset[str], frozenset[str]]

_BLOCK = 4096
_SCAN_BLOCK = 32768
# 繰り返す範囲がこの長さ（秒）以下なら、作った音を覚えておく
_REPEATED = 20.0
# 先に用意しておく長さ、鳴らし始めるのに必要な長さ、待った後に再開する長さ（秒）
_AHEAD = 20.0
_READY = 0.2
# 画面を動かしている間は、この長さ（秒）の音があれば、音の用意を休む
_ENOUGH = 3.0
_REST = 0.15
_RESUME = 1.0
# 再生中に内容が変わったとき、用意済みの音をそのまま使う長さ（秒）
_KEEP = 0.3
# 停止や、途中からの開始で雑音が出ないように音量を変える時間（秒）
_STOP_FADE = 0.01
_START_FADE = 0.003
_KEY_VELOCITY = 100
_TONE_LEVEL = 0.25
# 鍵盤を押している間の音は、まず短く作って鳴らし、その間に長い音を用意する（秒）
_KEY_LENGTHS = (1.0, 10.0)


@dataclass(frozen=True)
class _Request:
    """用意する内容。tick が None なら、今の再生位置を保つ。"""

    song: Song
    tones: Mapping[str, Tone]
    loop: bool
    span: tuple[int, int] | None
    tick: float | None


@dataclass(frozen=True)
class Status:
    """画面に示す状態。peak は調べ終わるまで None とし、progress で進み具合を示す。"""

    playing: bool
    waiting: bool
    tick: float
    peak: float | None
    progress: float
    # 最後まで鳴らして止まった回数
    finished: int


class _Plan:
    """1つの曲を、決まった範囲と繰り返し方で鳴らす手順。

    位置は、鳴らし始めからの標本数で表す。span があれば、その範囲だけを繰り返す。
    """

    def __init__(self, request: _Request, mixer: Mixer) -> None:
        self.request = request
        self.mixer = mixer
        self.timeline = mixer.timeline
        self._names = [line.track["id"] for line in self.timeline.lines]
        self._streams = [mixer.stream([name]) for name in self._names]
        # 繰り返す範囲の、区切りごとの音。戻るたびに、効果の響きを計算し直さずに済む
        self._parts: dict[int, Samples] = {}
        self._first = 0
        self._length: int | None = None
        # 鳴らし終わる位置。繰り返す場合は None
        self.total: int | None = None
        if request.span:
            self._first = self.timeline.sample(request.span[0])
            self._length = max(1, self.timeline.sample(request.span[1]) - self._first)
        elif self.timeline.passes is not None:
            self.total = self.timeline.total()
        self._mask: Mask | None = None
        self._levels = np.zeros(0, np.float32)

    def position(self, tick: float) -> int:
        return self._place(self.timeline.sample(round(tick)))

    def tick(self, position: int) -> float:
        return self.timeline.tick(self._sample(position))

    def follow(self, before: "_Plan", position: int) -> int:
        """before の位置に当たる、曲の同じ場所の位置を返す。"""
        mine, its = self.timeline, before.timeline
        if self.request.song["tempos"] != before.request.song["tempos"]:
            return self.position(before.tick(position))
        if (
            self.request.span == before.request.span
            and (mine.loops, mine.passes) == (its.loops, its.passes)
            and (mine.loop_start, mine.end) == (its.loop_start, its.end)
        ):
            return position
        return self._place(before._sample(position))

    def render(self, position: int, count: int, canceled: Callable[[], bool]) -> Samples | None:
        """トラックごとの左右の音を作る。途中で canceled が真を返せば、やめて None を返す。"""
        output = np.zeros((len(self._names), 2, count), np.float32)
        done = 0
        if self._length is None:
            return output if self._read(output, position, canceled) else None
        while done < count:
            number, offset = divmod((position + done) % self._length, _BLOCK)
            part = self._part(number, canceled)
            if part is None:
                return None
            size = min(count - done, part.shape[2] - offset)
            output[:, :, done : done + size] = part[:, :, offset : offset + size]
            done += size
        return output

    def _read(self, output: Samples, start: int, canceled: Callable[[], bool]) -> bool:
        """曲の start からの音を output に書く。やめた場合は偽を返す。"""
        for row, stream in zip(output, self._streams, strict=True):
            samples = stream.read(start, output.shape[2], canceled)
            if samples is None:
                return False
            row[:] = samples
        return True

    def _part(self, number: int, canceled: Callable[[], bool]) -> Samples | None:
        """繰り返す範囲を _BLOCK ごとに区切った、number 番目の音を返す。"""
        assert self._length is not None
        if number in self._parts:
            return self._parts[number]
        offset = number * _BLOCK
        size = min(_BLOCK, self._length - offset)
        part = np.zeros((len(self._names), 2, size), np.float32)
        if not self._read(part, self._first + offset, canceled):
            return None
        part *= self._edges(offset, size)
        if self._length <= _REPEATED * self.timeline.sample_rate:
            self._parts[number] = part
        return part

    def levels(self, mask: Mask) -> Samples:
        """消音と単独再生を反映した、トラックごとの音量を返す。単独再生を優先する。"""
        if self._mask is not mask:
            muted, soloed = mask
            audible = [name in soloed if soloed else name not in muted for name in self._names]
            self._levels, self._mask = np.array(audible, np.float32), mask
        return self._levels

    def _sample(self, position: int) -> int:
        """曲の中の標本の位置を返す。"""
        if self._length is not None:
            return self._first + position % self._length
        return int(self.timeline.positions(position, 1)[0])

    def _place(self, sample: int) -> int:
        if self._length is None:
            return min(sample, self.timeline.end)
        offset = sample - self._first
        return offset if 0 <= offset < self._length else 0

    def _edges(self, offset: int, count: int) -> Samples:
        """範囲の継ぎ目で雑音が出ないよう、両端で滑らかに変わる音量を返す。"""
        assert self._length is not None
        fade = max(1, round(_START_FADE * self.timeline.sample_rate))
        times = np.arange(offset, offset + count)
        distances = np.minimum(times + 1, self._length - times)
        return np.minimum(distances / fade, 1).astype(np.float32)


@dataclass
class _Block:
    plan: _Plan
    position: int
    samples: Samples


@dataclass
class _Voice:
    """鍵盤を押して鳴らす音。"""

    wave: Samples
    gains: Samples
    used: int = 0
    released: bool = False


class Engine:
    """曲の再生と、鍵盤の音を管理する。fill 以外は画面のスレッドから呼ぶ。"""

    def __init__(self, sample_rate: int = 44100) -> None:
        self.sample_rate = sample_rate
        # 音が聞こえるまでの遅れ（秒）。再生機器を開いた後に設定する
        self.latency = 0.0
        # 音を作れなくなった理由
        self.failure: str | None = None
        self._synthesizer = Synthesizer(sample_rate)
        self._condition = threading.Condition()
        # 求められている内容と、用意ができた内容
        self._request: _Request | None = None
        self._built: _Request | None = None
        self._plan: _Plan | None = None
        # ループの有無ごとのミックス
        self._mixers: dict[bool, Mixer] = {}
        # 用意した音、先頭の音の使った長さ、残りの長さ、次に用意する位置
        self._blocks: deque[_Block] = deque()
        self._used = self._queued = self._next = 0
        self._mask: Mask = (frozenset(), frozenset())
        self._last_levels: Samples | None = None
        self._playing = self._waiting = self._stopping = False
        # 次に鳴らす音を、滑らかに始めるか
        self._ramp = False
        # 止まっている位置と、再生を始めた位置
        self._tick = self._origin = 0.0
        self._finished = 0
        # 聞こえる時刻、手順、位置、長さ
        self._heard: deque[tuple[float, _Plan, int, int]] = deque(maxlen=256)
        self._voice: _Voice | None = None
        # 鍵盤の操作の番号。用意している間に離された音を鳴らさないために使う
        self._pressed = 0
        self._peak = 0.0
        self._scanned = self._scan_length = 0
        self._scanner: Stream | None = None
        # 画面の描画を優先して、音の用意を休む期限
        self._rest_until = 0.0
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="synthesis", daemon=True)
        self._thread.start()

    # ---- 操作 ----

    def load(self, song: Song, tones: Mapping[str, Tone], reset: bool = False) -> None:
        """曲を差し替える。再生中なら止めずに、少し先から新しい内容にする。"""
        with self._condition:
            before = self._request
            loop = before.loop if before else True
            if reset or not before:
                self._halt()
                self._tick = self._origin = 0.0
                self._submit(_Request(song, tones, loop, None, 0.0))
            else:
                tick = self._pending_tick()
                self._submit(replace(before, song=song, tones=tones, tick=tick))

    def set_loop(self, loop: bool) -> None:
        with self._condition:
            if self._request and self._request.loop != loop:
                self._submit(replace(self._request, loop=loop, tick=self._pending_tick()))

    def set_span(self, span: tuple[int, int] | None) -> None:
        """繰り返す範囲を tick で指定する。None なら曲全体とする。"""
        with self._condition:
            if self._request and self._request.span != span:
                self._submit(replace(self._request, span=span, tick=self._pending_tick()))

    def set_mask(self, muted: Collection[str], soloed: Collection[str]) -> None:
        with self._condition:
            self._mask = (frozenset(muted), frozenset(soloed))

    def seek(self, tick: float) -> None:
        with self._condition:
            if self._request:
                self._tick = self._origin = tick
                self._clear()
                self._submit(replace(self._request, tick=tick))

    def play(self) -> None:
        with self._condition:
            if self._request and not self._playing:
                self._origin = self._tick
                self._playing = self._waiting = self._ramp = True
                self._condition.notify_all()

    def stop(self) -> None:
        """音量を短い時間で下げて止める。位置は止めた場所に残す。"""
        with self._condition:
            if self._waiting:
                self._halt()
            elif self._playing:
                self._stopping = True

    def halt(self) -> None:
        """再生機器を使えなくなったときに、すぐに止める。"""
        with self._condition:
            self._halt()
            self._voice = None

    def press(self, track_id: str, key: int) -> None:
        """鍵盤の音を鳴らし始める。音は別のスレッドで作る。"""
        with self._condition:
            self._pressed += 1
            number, request = self._pressed, self._request
        if request:
            arguments = (number, request, track_id, key)
            threading.Thread(target=self._sound_key, args=arguments, daemon=True).start()

    def preview(self, tone: Tone, pitch: int = 69) -> None:
        """音色を、曲の設定によらずに鳴らし始める。"""
        with self._condition:
            self._pressed += 1
            number = self._pressed
        arguments = (number, tone, pitch, np.full(2, _TONE_LEVEL, np.float32))
        threading.Thread(target=self._sound, args=arguments, daemon=True).start()

    def release(self) -> None:
        """鍵盤の音を止める。"""
        with self._condition:
            self._pressed += 1
            if self._voice:
                self._voice.released = True

    def rest(self) -> None:
        """画面を滑らかに動かすため、音に余裕があれば、その用意を少しの間休む。"""
        self._rest_until = time.monotonic() + _REST

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._halt()
            self._condition.notify_all()
        self._thread.join(timeout=5)

    # ---- 状態 ----

    @property
    def active(self) -> bool:
        """音を出しているか、これから出すかを返す。"""
        return self._playing or self._voice is not None

    def status(self) -> Status:
        with self._condition:
            scanned = self._scan_length > 0 and self._scanned >= self._scan_length
            return Status(
                self._playing,
                self._waiting,
                self._heard_tick() if self._playing else self._tick,
                self._peak if scanned else None,
                self._scanned / self._scan_length if self._scan_length else 0.0,
                self._finished,
            )

    def _heard_tick(self) -> float:
        """今聞こえている位置を返す。"""
        now = time.monotonic()
        found = None
        for entry in self._heard:
            if entry[0] > now and found:
                break
            found = entry
        if found is None:
            return self._tick
        at, plan, position, count = found
        return plan.tick(position + min(max(0, int((now - at) * self.sample_rate)), count))

    # ---- 再生機器へ渡す音 ----

    def fill(self, frames: int) -> NDArray[np.int16]:
        """次の音を返す。再生機器のスレッドから呼ばれるため、短い時間で終える。"""
        output = np.zeros((frames, 2), np.float32)
        with self._condition:
            if self._playing:
                self._mix_song(output)
                self._condition.notify_all()
            if self._voice:
                self._mix_voice(output, self._voice)
        return to_pcm16(output)

    def _mix_song(self, output: Samples) -> None:
        if self._waiting and not self._is_ready():
            return
        self._waiting = False
        limit = len(output)
        if self._stopping:
            limit = min(limit, round(_STOP_FADE * self.sample_rate))
        short = round(_START_FADE * self.sample_rate)
        at = time.monotonic() + self.latency
        done = 0
        while done < limit and self._blocks:
            block = self._blocks[0]
            size = min(limit - done, block.samples.shape[-1] - self._used)
            position = block.position + self._used
            part = output[done : done + size]
            self._mix_tracks(part, block, short)
            if self._ramp and position > 0:
                # 音の途中から始めるときに、雑音が出ないようにする
                part[:short] *= _slope(0, 1, len(part[:short]))
            self._ramp = False
            self._heard.append((at + done / self.sample_rate, block.plan, position, size))
            done += size
            self._advance(size)
        if self._stopping:
            output[:done] *= _slope(1, 0, done)
            self._halt()
        elif done < limit and self._is_complete():
            self._finish()
        elif done < limit:
            # 用意が間に合わない場合は、飛ばさずに続きを待つ
            tail = output[max(0, done - short) : done]
            tail *= _slope(1, 0, len(tail))
            self._waiting = self._ramp = True

    def _mix_tracks(self, output: Samples, block: _Block, fade: int) -> None:
        samples = block.samples[:, :, self._used : self._used + len(output)]
        levels, before = block.plan.levels(self._mask), self._last_levels
        output[:] = np.tensordot(levels, samples, 1).T
        if before is not None and before is not levels and before.shape == levels.shape:
            # 消音などで雑音が出ないよう、前の音量から滑らかに変える
            part = output[:fade]
            change = np.tensordot(before - levels, samples[:, :, :fade], 1).T
            part += change * _slope(1, 0, len(part))
        self._last_levels = levels

    def _mix_voice(self, output: Samples, voice: _Voice) -> None:
        part = voice.wave[voice.used : voice.used + len(output)]
        voice.used += len(part)
        if voice.released:
            part = part[: round(_STOP_FADE * self.sample_rate)]
            part = part * _slope(1, 0, len(part))[:, 0]
        output[: len(part)] += part[:, None] * voice.gains
        if voice.released or voice.used >= len(voice.wave):
            self._voice = None

    def _advance(self, size: int) -> None:
        self._used += size
        self._queued -= size
        if self._used >= self._blocks[0].samples.shape[-1]:
            self._blocks.popleft()
            self._used = 0

    def _is_ready(self) -> bool:
        """鳴らし始められるだけの音があるかを返す。"""
        if self._is_complete():
            return True
        # 再生の途中で待った場合は、すぐにまた止まらないように多めに用意する
        seconds = _RESUME if self._heard else _READY
        return self._built is self._request and self._queued >= seconds * self.sample_rate

    def _is_complete(self) -> bool:
        """最後まで用意できたかを返す。"""
        plan = self._plan
        return (
            plan is not None
            and self._built is self._request
            and plan.total is not None
            and self._next >= plan.total
        )

    def _halt(self) -> None:
        """その場で止める。残りの用意した音は、次の再生に使う。"""
        if self._playing and self._built is not None and self._heard:
            if self._blocks:
                block = self._blocks[0]
                self._tick = block.plan.tick(block.position + self._used)
            elif self._plan:
                self._tick = self._plan.tick(self._next)
        self._playing = self._waiting = self._stopping = False
        self._last_levels = None
        self._heard.clear()

    def _finish(self) -> None:
        """最後まで鳴らした後、再生を始めた位置へ戻す。"""
        self._halt()
        self._finished += 1
        self._tick = self._origin
        self._clear()
        assert self._request
        self._submit(replace(self._request, tick=self._tick))

    # ---- 音の用意 ----

    def _submit(self, request: _Request) -> None:
        self._request = request
        self._condition.notify_all()

    def _pending_tick(self) -> float | None:
        """まだ反映していない移動先があれば、それを引き継ぐ。"""
        assert self._request
        return None if self._built is self._request else self._request.tick

    def _clear(self) -> None:
        self._blocks.clear()
        self._heard.clear()
        self._used = self._queued = 0
        self._waiting, self._ramp = self._playing, True

    def _has_work(self) -> bool:
        if self._closed or self._request is not self._built:
            return True
        return self._plan is not None and (self._needs_block() or self._needs_scan())

    def _needs_block(self) -> bool:
        assert self._plan
        total = self._plan.total
        return self._queued < _AHEAD * self.sample_rate and (total is None or self._next < total)

    def _rests(self) -> bool:
        enough = self._is_complete() or self._queued >= _ENOUGH * self.sample_rate
        return enough and time.monotonic() < self._rest_until

    def _needs_scan(self) -> bool:
        return self._scanned < self._scan_length

    def _run(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(self._has_work)
                if self._closed:
                    return
                request, built = self._request, self._built
                needs_block = request is built and self._needs_block()
            assert request
            if request is built and self._rests():
                time.sleep(0.02)
                continue
            try:
                if request is not built:
                    self._prepare(request)
                elif needs_block:
                    self._render_next()
                else:
                    self._scan_next(request)
            except Exception as error:
                # 音を作れなくても、画面は使えるようにする
                with self._condition:
                    self.failure = f"{type(error).__name__}: {error}"
                    self._halt()
                    self._clear()
                    self._built, self._plan = request, None

    def _prepare(self, request: _Request) -> None:
        before = self._built
        if not (before and before.song is request.song and before.tones is request.tones):
            self._mixers = {}
        loops = request.song["loop_start"] is not None
        plan = _Plan(request, self._mixer(request, request.loop and loops))
        # 最大振幅は、書き出しと同じ範囲で調べる
        whole = self._mixer(request, loops).timeline
        length = whole.end + whole.loop_shift() if loops else whole.total()
        with self._condition:
            if not (before and before.song is request.song and before.tones is request.tones):
                self._peak, self._scanned, self._scan_length = 0.0, 0, length
                # 再生と離れた位置を読むため、別に用意する
                self._scanner = self._mixer(request, loops).stream()
            self._switch(plan, request.tick)
            self._built, self._plan = request, plan
            self.failure = None

    def _mixer(self, request: _Request, loop: bool) -> Mixer:
        if loop not in self._mixers:
            passes = None if loop else 1
            self._mixers[loop] = Mixer(request.song, request.tones, self._synthesizer, passes)
        return self._mixers[loop]

    def _switch(self, plan: _Plan, tick: float | None) -> None:
        """用意する手順を替える。再生中は、聞こえる音が途切れないように少し残す。"""
        before = self._plan
        if tick is not None or before is None or not self._playing:
            self._clear()
            self._next = plan.position(self._tick if tick is None else tick)
            return
        source, position = before, self._next
        kept: deque[_Block] = deque()
        count = -self._used
        while self._blocks and count < _KEEP * self.sample_rate:
            block = self._blocks.popleft()
            kept.append(block)
            count += block.samples.shape[-1]
            source, position = block.plan, block.position + block.samples.shape[-1]
        self._blocks, self._queued = kept, max(0, count)
        self._next = plan.follow(source, position)

    def _render_next(self) -> None:
        plan, position = self._plan, self._next
        assert plan
        count = _BLOCK if plan.total is None else min(_BLOCK, plan.total - position)
        samples = plan.render(position, count, lambda: self._request is not self._built)
        if samples is None:
            return
        with self._condition:
            # 作っている間に位置や内容が変わった場合は捨てる
            if self._request is self._built:
                self._blocks.append(_Block(plan, position, samples))
                self._queued += count
                self._next += count

    def _scan_next(self, request: _Request) -> None:
        """用意が済んだ後の時間を使い、曲全体の最大振幅を調べる。"""
        start = self._scanned
        assert self._scanner
        count = min(_SCAN_BLOCK, self._scan_length - start)
        # 再生に使う音の用意を優先する
        output = self._scanner.read(
            start, count, lambda: self._request is not request or self._needs_block()
        )
        if output is None:
            return
        with self._condition:
            self._peak = max(self._peak, float(np.abs(output).max(initial=0)))
            self._scanned += count

    # ---- 鍵盤の音 ----

    def _sound_key(self, number: int, request: _Request, track_id: str, key: int) -> None:
        track = find(request.song["tracks"], track_id)
        if track is None:
            return
        name, pitch, volume = track.get("tone"), key, 1.0
        if track["type"] == "drum":
            assigned = next((item for item in track["keys"] if item["key"] == key), None)
            if assigned is None:
                return
            name, pitch, volume = assigned["tone"], assigned["pitch"], assigned["volume"]
        tone = request.tones.get(name) if name else None
        if tone is None:
            return
        level = request.song["volume"] * track["volume"] * volume * _KEY_VELOCITY / 127
        angle = (track["pan"] + 1) * math.pi / 4
        gains = np.array([math.cos(angle), math.sin(angle)], np.float32) * level**2
        self._sound(number, tone, pitch, gains)

    def _sound(self, number: int, tone: Tone, pitch: int, gains: Samples) -> None:
        voice = None
        for seconds in _KEY_LENGTHS:
            count = round(seconds * self.sample_rate)
            frequency = 440 * 2 ** ((pitch - 69) / 12)
            settings = tone.document["tone"]
            rendered = retro_synth.render(settings, frequency, 1.0, count, self.sample_rate)
            wave = rendered[:count].astype(np.float32)
            with self._condition:
                if number != self._pressed:
                    return
                if voice is None:
                    voice = self._voice = _Voice(wave, gains)
                elif self._voice is voice:
                    voice.wave = wave


def _slope(first: float, last: float, count: int) -> Samples:
    """first から last まで直線で変わる音量を、左右に掛けられる形で返す。"""
    return np.linspace(first, last, count, dtype=np.float32)[:, None]
