"""試聴の音が書き出しと一致し、操作が正しく反映されることを確かめる。"""

import threading
import time

import numpy as np
import pytest
import retro_synth
from test_synthesis import ALL, busy_song, make, track

from retro_music_master.gui.engine import Engine
from retro_music_master.output.audio import to_pcm16
from retro_music_master.song.document import copy_song
from retro_music_master.synthesis.mixer import Mixer
from retro_music_master.synthesis.synthesizer import Synthesizer

RATE = 22050


def timeline_of(song, passes=None):
    return Mixer(song, ALL, Synthesizer(RATE), passes).timeline


def expected(song, start, count, passes=None, tracks=None):
    mixer = Mixer(song, ALL, Synthesizer(RATE), passes)
    return to_pcm16(mixer.render(start, count, tracks)).astype(int)


def wait(condition, seconds=30):
    limit = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < limit, "時間内に終わらない"
        time.sleep(0.002)


@pytest.fixture
def engine():
    engine = Engine(RATE)
    yield engine
    engine.close()
    assert engine.failure is None


def listen(engine, count, size=441):
    """機器の代わりに音を受け取る。用意を待つ間の無音は含めない。"""
    parts, total = [], 0

    def prepared():
        with engine._condition:
            enough = engine._queued >= size or engine._is_complete()
            return not engine._playing or (enough and (not engine._waiting or engine._is_ready()))

    while total < count:
        wait(prepared)
        if not engine._playing:
            break
        parts.append(engine.fill(min(size, count - total)).astype(int))
        total += len(parts[-1])
    return np.concatenate(parts)


def assert_same(heard, sound, skip=0):
    assert np.abs(heard[skip:] - sound[skip:]).max() <= 1


def test_matches_rendering_through_the_loop(engine):
    song = busy_song(loop_start=960)
    timeline = timeline_of(song)
    count = timeline.end + timeline.loop_length * 2
    engine.load(song, ALL, reset=True)
    engine.play()
    assert_same(listen(engine, count), expected(song, 0, count))


def test_plays_to_the_end_without_loop(engine):
    song = busy_song(loop_start=960)
    engine.load(song, ALL, reset=True)
    engine.set_loop(False)
    engine.play()
    heard = listen(engine, RATE * 60)
    total = timeline_of(song, 1).total()
    assert_same(heard[:total], expected(song, 0, total, 1))
    assert not heard[total:].any()
    status = engine.status()
    assert (status.playing, status.tick, status.finished) == (False, 0, 1)


def test_starts_in_the_middle_with_sounding_notes(engine):
    song = busy_song()
    engine.load(song, ALL, reset=True)
    engine.seek(700)
    engine.play()
    start = timeline_of(song).sample(700)
    assert_same(listen(engine, 10000), expected(song, start, 10000), 100)


def test_range_is_repeated(engine):
    song = busy_song()
    engine.load(song, ALL, reset=True)
    engine.set_span((480, 960))
    engine.play()
    timeline = timeline_of(song)
    first, length = timeline.sample(480), timeline.sample(960) - timeline.sample(480)
    heard = listen(engine, length * 3)
    inner = expected(song, first, length)
    for number in range(3):
        part = heard[number * length : (number + 1) * length]
        assert_same(part[:-100], inner[:-100], 100)
    assert 479 <= engine.status().tick <= 960


def test_mute_and_solo_are_immediate(engine):
    song = busy_song()
    names = [item["id"] for item in song["tracks"]]
    engine.load(song, ALL, reset=True)
    engine.play()
    listen(engine, 4410)
    engine.set_mask({names[0]}, ())
    assert_same(listen(engine, 4410), expected(song, 4410, 4410, None, names[1:]), 100)
    # 単独再生は消音より優先する
    engine.set_mask({names[0]}, {names[0]})
    assert_same(listen(engine, 4410), expected(song, 8820, 4410, None, names[:1]), 100)


@pytest.mark.parametrize("loop", [True, False])
def test_changes_while_playing_start_a_little_later(engine, loop):
    song = make([track("organ", (0, 19200, 60))], loop_start=0)
    changed = copy_song(song)
    changed["tracks"][0]["volume_curve"] = [[0, 0.5, "linear"]]
    engine.load(song, ALL, reset=True)
    engine.play()
    heard = [listen(engine, 4410)]
    engine.load(changed, ALL)
    # ループの切り替えが重なっても、位置は飛ばない
    engine.set_loop(loop)
    wait(lambda: engine._built is engine._request)
    heard.append(listen(engine, RATE * 2))
    heard = np.concatenate(heard)
    before, after = (expected(item, 0, len(heard)) for item in (song, changed))
    same = np.abs(heard - before).max(axis=1) <= 1
    switch = int(np.argmin(same))
    assert 4410 < switch < 4410 + RATE
    assert_same(heard[switch:], after[switch:])


def test_position_follows_a_new_tempo(engine):
    song = make([track("organ", (0, 19200, 60))])
    slower = copy_song(song)
    slower["tempos"] = [{"start": 0, "bpm": 60}]
    engine.load(song, ALL, reset=True)
    engine.seek(4800)
    engine.load(slower, ALL)
    engine.play()
    listen(engine, 441)
    assert engine.status().tick == pytest.approx(4800, abs=30)


def test_stop_fades_and_keeps_the_position(engine):
    song = make([track("organ", (0, 19200, 60))])
    engine.load(song, ALL, reset=True)
    engine.play()
    listen(engine, 11025)
    engine.stop()
    tail = engine.fill(2000)
    assert tail[:200].any() and not tail[221:].any()
    status = engine.status()
    # 120 BPM では、1秒が 960 tick に当たる
    assert not status.playing and status.tick == pytest.approx((11025 + 220) / RATE * 960, abs=1)
    engine.play()
    start = 11025 + 220
    assert_same(listen(engine, 4410), expected(song, start, 4410), 100)


def test_waits_instead_of_skipping(engine, monkeypatch):
    song = busy_song()
    gate = threading.Event()
    render = retro_synth.render

    def slow(*arguments):
        gate.wait(20)
        return render(*arguments)

    monkeypatch.setattr(retro_synth, "render", slow)
    engine.load(song, ALL, reset=True)
    engine.play()
    assert not engine.fill(441).any()
    assert engine.status().waiting
    gate.set()
    assert_same(listen(engine, 8820), expected(song, 0, 8820))


def test_peak_matches_rendering(engine):
    song = busy_song(loop_start=960)
    engine.load(song, ALL, reset=True)
    wait(lambda: engine.status().peak is not None)
    timeline = timeline_of(song)
    count = timeline.end + timeline.loop_shift()
    peak = np.abs(Mixer(song, ALL, Synthesizer(RATE)).render(0, count)).max()
    assert engine.status().peak == pytest.approx(peak)


def test_keyboard_sound(engine):
    drum = {"id": "d", "type": "drum", "keys": [{"key": 36, "tone": "noise"}], "notes": []}
    engine.load(make([track("organ"), drum]), ALL, reset=True)
    for name, key in (("t_organ", 60), ("d", 36)):
        engine.press(name, key)
        wait(lambda: engine._voice)
        assert engine.fill(4410).any()
        wait(lambda: len(engine._voice.wave) > RATE * 5)
        assert engine.fill(RATE * 2).any() == (name == "t_organ") and engine.active
        engine.release()
        tail = engine.fill(1000)
        assert tail[:200].any() == (name == "t_organ")
        assert not tail[221:].any() and not engine.active
    # 割り当てのない鍵では鳴らない
    engine.press("d", 40)
    time.sleep(0.05)
    assert not engine.active


def test_long_key_sound_starts_the_same():
    """長い音に差し替えても、音がつながる。"""
    for name, tone in ALL.items():
        short, long = (
            retro_synth.render(tone.document["tone"], 440, 1.0, count, RATE)[:RATE]
            for count in (RATE, RATE * 3)
        )
        assert np.abs(short - long).max() < 1e-6, name


def test_empty_song(engine):
    engine.load(make([]), ALL, reset=True)
    engine.set_loop(False)
    engine.play()
    assert not listen(engine, RATE * 5).any()
    assert not engine.status().playing


def test_failures_are_reported(monkeypatch):
    def fail(*_):
        raise RuntimeError("試験")

    engine = Engine(RATE)
    render = retro_synth.render
    monkeypatch.setattr(retro_synth, "render", fail)
    engine.load(busy_song(), ALL, reset=True)
    engine.play()
    wait(lambda: engine.failure)
    assert not engine.status().playing
    # 直った曲を読み込めば、再び使える
    monkeypatch.setattr(retro_synth, "render", render)
    engine.load(busy_song(), ALL)
    wait(lambda: engine._queued)
    assert engine.failure is None
    engine.close()


def test_many_operations_in_succession(engine):
    """操作が重なっても、止まったり誤った状態になったりしない。"""
    songs = [busy_song(loop_start=start) for start in (None, 0, 960)]
    engine.load(songs[0], ALL, reset=True)
    engine.play()
    generator = np.random.default_rng(1)
    for number in range(400):
        choice = generator.integers(7)
        tick = int(generator.integers(0, 1900))
        if choice == 0:
            engine.load(songs[number % 3], ALL)
        elif choice == 1:
            engine.seek(tick)
        elif choice == 2:
            engine.set_loop(bool(number % 2))
        elif choice == 3:
            engine.set_span(None if number % 2 else (tick, tick + 100))
        elif choice == 4:
            engine.stop()
        else:
            engine.play()
        engine.fill(441)
        with engine._condition:
            lengths = sum(block.samples.shape[-1] for block in engine._blocks)
            assert engine._queued == lengths - engine._used
        assert 0 <= engine.status().tick <= 1920 * 4
        time.sleep(0.001)
    engine.load(songs[2], ALL, reset=True)
    engine.set_loop(True)
    engine.play()
    assert_same(listen(engine, 8820), expected(songs[2], 0, 8820))


def wet_song(**items):
    """3つの効果を使い、響きが範囲より長い曲を返す。"""
    song = busy_song(**items)
    for track in song["tracks"]:
        track.update(echo=0.5, reverb=0.5, chorus=0.5)
    return song


def test_effects_match_rendering(engine):
    song = wet_song(loop_start=960)
    timeline = timeline_of(song)
    count = timeline.end + timeline.loop_length
    engine.load(song, ALL, reset=True)
    engine.play()
    assert_same(listen(engine, count), expected(song, 0, count))
    # 再生の合間に調べる最大振幅も、書き出しと同じになる
    wait(lambda: engine.status().peak is not None)
    whole = Mixer(song, ALL, Synthesizer(RATE)).render(0, timeline.end + timeline.loop_shift())
    assert engine.status().peak == pytest.approx(np.abs(whole).max(), abs=1e-5)


def test_effects_in_a_repeated_range(engine):
    song = wet_song()
    engine.load(song, ALL, reset=True)
    engine.set_span((480, 600))
    engine.play()
    timeline = timeline_of(song)
    first, length = timeline.sample(480), timeline.sample(600) - timeline.sample(480)
    heard = listen(engine, length * 5)
    inner = expected(song, first, length)
    for number in range(5):
        part = heard[number * length : (number + 1) * length]
        assert_same(part[:-100], inner[:-100], 100)


def test_mute_includes_effects(engine):
    song = wet_song()
    name = song["tracks"][0]["id"]
    engine.load(song, ALL, reset=True)
    engine.set_mask(frozenset(), frozenset({name}))
    engine.play()
    assert_same(listen(engine, 20000), expected(song, 0, 20000, tracks=[name]), 100)
