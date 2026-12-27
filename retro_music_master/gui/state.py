"""画面の部品が共有する、曲と表示の状態。"""

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import QObject, Signal

from retro_music_master.gui.clipboard import Clipboard
from retro_music_master.gui.disk import Content
from retro_music_master.gui.phrase_marks import Mark, phrase_marks
from retro_music_master.song.document import Note, Song, Track, find, new_song, song_end
from retro_music_master.song.fields import MAXIMUM_TICK
from retro_music_master.song.folder import Tone, tone_names
from retro_music_master.song.operations import Edited
from retro_music_master.song.pitch import HIGHEST_NOTE, LOWEST_NOTE
from retro_music_master.song.timing import Meters, Tempos

KEYS = HIGHEST_NOTE - LOWEST_NOTE + 1

# 曲全体を表示するときに狭められる限界（四分音符の画素数）
_NARROWEST = 2.0
# 音符のない曲で、縦の中央に見せる音（F#4）
_CENTER_NOTE = 66
# 鍵 1 つの、標準の高さと、拡大と縮小の限界（画素数）
_KEY_HEIGHT = 12.0
_KEY_HEIGHTS = (3.0, 40.0)
# 鍵盤の上の Ctrl＋ホイールで広げられる、標準の高さに対する倍率
_TALLEST = 2.0
# ホイールで広げられる、曲を開いたときの幅に対する倍率
_WIDEST = 4.0
_QUARTER = 480


class NoteTable:
    """多くの音符を速く描くために、値ごとの配列にしたもの。"""

    def __init__(self, track: Track) -> None:
        # 変わったトラックだけを作り直すために覚えておく
        self.track = track
        self.notes = notes = track["notes"]
        self.starts = np.array([note["start"] for note in notes], np.int64)
        self.lengths = np.array([note["length"] for note in notes], np.int64)
        self.pitches = np.array([note["pitch"] for note in notes], np.int64)
        self.velocities = np.array([note["velocity"] for note in notes], np.int64)
        self.ends = self.starts + self.lengths
        self._longest = int(self.lengths.max(initial=0))

    def within(self, start: float, end: float) -> NDArray[np.int64]:
        """範囲に少しでも入る音符の番号を返す。"""
        first = np.searchsorted(self.starts, start - self._longest)
        last = np.searchsorted(self.starts, end)
        numbers = np.arange(first, last)
        return numbers[self.ends[first:last] > start]

    def others(self, ignored: Collection[str]) -> NDArray[np.bool_]:
        """ignored に含まれない音符を真とした表を返す。"""
        if not ignored:
            return np.ones(len(self.notes), bool)
        return np.array([note["id"] not in ignored for note in self.notes], bool)

    def at(self, tick: float, pitch: int) -> Note | None:
        for number in reversed(self.within(tick, tick + 1)):
            if self.pitches[number] == pitch and self.starts[number] <= tick:
                return self.notes[number]
        return None


@dataclass(frozen=True)
class Placement:
    """置こうとしている音符。"""

    start: int
    length: int
    pitch: int
    velocity: int = 100
    # 滑りとレガートの指定。複製や貼り付けで引き継ぐ
    phrase: Mapping[str, Any] = field(default_factory=dict)


def can_place(
    track: Track, table: NoteTable, ignored: Collection[str], notes: list[Placement]
) -> bool:
    """音符を置けるかを、ドラッグ中に調べられる速さで判定する。曲末より後にも置ける。"""
    pitches = {note.pitch for note in notes}
    if track["type"] == "drum" and not pitches <= {key["key"] for key in track["keys"]}:
        return False
    if min(pitches) < LOWEST_NOTE or max(pitches) > HIGHEST_NOTE:
        return False
    starts = np.array([note.start for note in notes])
    ends = starts + np.array([note.length for note in notes])
    if starts.min() < 0 or (ends <= starts).any() or ends.max() > MAXIMUM_TICK:
        return False
    kept = table.others(ignored)
    lines = np.concatenate([table.pitches[kept], [note.pitch for note in notes]])
    if track["mode"] == "mono":
        lines = np.zeros(len(lines), np.int64)
    starts = np.concatenate([table.starts[kept], starts])
    ends = np.concatenate([table.ends[kept], ends])
    order = np.lexsort((starts, lines))
    starts, ends, lines = starts[order], ends[order], lines[order]
    return not ((starts[1:] < ends[:-1]) & (lines[1:] == lines[:-1])).any()


@dataclass(frozen=True)
class Difference:
    """読み直しで変わった音符。changed には、加わった音符も含める。"""

    changed: frozenset[str] = frozenset()
    added: int = 0
    edited: int = 0
    removed: int = 0

    def __bool__(self) -> bool:
        return bool(self.changed) or self.removed > 0


@dataclass(frozen=True)
class Shown:
    """別の曲へ切り替える前の、選択、試聴、表示範囲。戻ったときに同じ状態にする。"""

    content: Content
    track_id: str | None
    tone_id: str | None
    drum_id: str | None
    selected: frozenset[str]
    muted: frozenset[str]
    soloed: frozenset[str]
    tick: float
    span: tuple[int, int] | None
    highlighted: frozenset[str]
    # ピアノロールの表示範囲（tick、横の倍率、縦の位置、鍵の高さ、曲を開いたときの横の倍率）
    place: tuple[float, float, float, float, float]
    owner: object


class State(QObject):
    """曲、選択中のトラック、消音と単独再生、再生位置。"""

    song_changed = Signal()
    track_changed = Signal()
    # 一覧などでトラックを選んだとき。音符が見える位置へ、表示を動かす
    track_picked = Signal()
    mix_changed = Signal()
    note_changed = Signal()
    tick_changed = Signal()
    span_changed = Signal()
    bars_changed = Signal()
    options_changed = Signal()
    # 編集した音符の音高と、操作を断った理由を知らせる
    sounded = Signal(int)
    refused = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.content = Content(new_song("新しい曲"), {})
        # 操作の対象とするトラック
        self.track_id: str | None = None
        # 音色とドラムを同時に編集するか。種類ごとに、最後に選んだトラックを覚えておく
        self.dual = False
        self.tone_id: str | None = None
        self.drum_id: str | None = None
        # 選択中のトラックの中で選んだ音符と、変化曲線の点の番号
        self.selected: frozenset[str] = frozenset()
        self.point: int | None = None
        # 操作を適用する関数。登録する音色も一緒に渡せる。画面全体が設定する
        self.apply: Callable[..., Edited | None] = lambda *_: None
        # 操作を試聴だけに反映し、誤りがあれば理由を返す関数。空の並びなら、今の曲に戻す。
        # tones は一緒に登録する音色、span は繰り返す範囲、solo はそれだけを鳴らすトラックとする
        self.preview: Callable[..., str] = lambda *_, **__: ""
        # 再生と停止を切り替え、再生中かを返す関数
        self.toggle_play: Callable[[], bool] = lambda: False
        self.is_playing: Callable[[], bool] = lambda: False
        self.muted: frozenset[str] = frozenset()
        self.soloed: frozenset[str] = frozenset()
        # 右クリックの「単独で再生」で、止めるまで 1 つだけ鳴らすトラック
        self.alone: str | None = None
        self.tick = 0.0
        # 繰り返す範囲（tick）
        self.span: tuple[int, int] | None = None
        # 小節単位の編集で選んでいる、最初と最後の小節。選んでいる間は、音符を編集しない
        self.bars: tuple[int, int] | None = None
        # 開いている曲の目印。曲を開くたびに変え、タブで戻ったときは元に戻す
        self.owner = object()
        self.show_others = True
        # スナップの単位（tick）。0 はスナップなし
        self.snap = 120
        self.highlighted: frozenset[str] = frozenset()
        # コピーしたトラックと音色。曲を切り替えても残し、別の曲へ貼り付けられるようにする
        self.clipboard = Clipboard()
        self._marks: tuple[Track, Tone | None, int | None, dict[str, Mark]] | None = None
        self._update()

    @property
    def song(self) -> Song:
        return self.content.song

    @property
    def track(self) -> Track | None:
        return find(self.song["tracks"], self.track_id) if self.track_id else None

    @property
    def editable(self) -> tuple[str, ...]:
        """編集できるトラックを、重ねる順に返す。2 つあるのは、音色とドラムの同時編集だけとする。"""
        if self.dual and self.tone_id and self.drum_id:
            return self.tone_id, self.drum_id
        return (self.track_id,) if self.track_id else ()

    @property
    def drum_rows(self) -> dict[int, str]:
        """同時編集で、ドラムへの入力とする鍵と音色 ID を返す。"""
        if len(self.editable) < 2:
            return {}
        drum = find(self.song["tracks"], self.drum_id)
        return {key["key"]: key["tone"] for key in drum["keys"]}

    def input_track(self, pitch: int) -> str | None:
        """この高さに加える音符の、入力先のトラックを返す。"""
        if len(self.editable) < 2:
            return self.track_id
        return self.drum_id if pitch in self.drum_rows else self.tone_id

    @property
    def tone(self) -> Tone | None:
        """選択中のトラックの音色を返す。ドラムと、使えない音色では None とする。"""
        return self._tone_of(self.track)

    def _tone_of(self, track: Track | None) -> Tone | None:
        return self.content.tones.get(track.get("tone", "")) if track else None

    @property
    def marks(self) -> dict[str, Mark]:
        """編集中のトラックの、滑りとレガートの印を返す。同時編集では、音色のトラックの印とする。"""
        track = find(self.song["tracks"], self.editable[0]) if self.editable else None
        if track is None:
            return {}
        tone, loop = self._tone_of(track), self.song["loop_start"]
        # 選択が変わるたびに調べ直さずに済むよう、元の値が同じなら使い回す
        before = self._marks
        if not (before and before[0] is track and before[1] is tone and before[2] == loop):
            unpitched = tone is not None and tone.document["pitch_mode"] == "unpitched"
            before = self._marks = track, tone, loop, phrase_marks(track, loop, unpitched)
        return before[3]

    @property
    def note(self) -> Note | None:
        """1つだけ選んでいる場合の音符を返す。"""
        notes = self.selected_notes()
        return notes[0] if len(notes) == 1 else None

    def selected_notes(self) -> list[Note]:
        track = self.track
        if not track or not self.selected:
            return []
        return [note for note in track["notes"] if note["id"] in self.selected]

    def shown(self, place: tuple[float, float, float, float, float]) -> Shown:
        """別の曲へ切り替える前に、今の状態を返す。"""
        return Shown(
            self.content, self.track_id, self.tone_id, self.drum_id, self.selected, self.muted,
            self.soloed, self.tick, self.span, self.highlighted, place, self.owner,
        )  # fmt: skip

    def resume(self, content: Content, shown: Shown) -> None:
        """前に表示していた曲へ戻る。その間に外部の更新を読み直していれば、合わない選択を外す。"""
        self.track_id, self.tone_id, self.drum_id = shown.track_id, shown.tone_id, shown.drum_id
        self.selected, self.muted, self.soloed = shown.selected, shown.muted, shown.soloed
        self.alone = None
        self.tick, self.span, self.bars = shown.tick, shown.span, None
        self.owner = shown.owner
        self.update(content, shown.highlighted, switched=True)
        self.set_tick(min(self.tick, float(self.end)))

    def open(self, content: Content) -> None:
        """別の曲を表示する。"""
        self.content = content
        tracks = content.song["tracks"]
        self.track_id = tracks[0]["id"] if tracks else None
        self.tone_id = self.drum_id = None
        self._settle()
        self.selected, self.point = frozenset(), None
        self.muted = self.soloed = self.highlighted = frozenset()
        self.alone = None
        self.tick, self.span, self.bars = 0.0, None, None
        self.owner = object()
        self._update()
        self._notify(switched=True)

    def reload(self, content: Content, keep: bool = False) -> Difference:
        """同じ曲の新しい内容にする。選択と再生位置は保つ。keep では、前の強調も残す。"""
        difference = compare(self.song, content.song)
        before = self.highlighted if keep else frozenset()
        self.update(content, difference.changed | before)
        return difference

    def update(
        self, content: Content, highlighted: frozenset[str] = frozenset(), switched: bool = False
    ) -> None:
        """編集した内容にする。選択と再生位置は保つ。"""
        self.content = content
        names = [track["id"] for track in content.song["tracks"]]
        switched = switched or self.track_id not in names
        self._settle()
        track = self.track
        if self.selected:
            self.selected &= frozenset(note["id"] for note in track["notes"]) if track else frozenset()
        self.point = None
        self.muted &= frozenset(names)
        self.soloed &= frozenset(names)
        if self.alone not in names:
            self.alone = None
        self.highlighted = highlighted
        self._update()
        if self.span and self.span[1] > self.end:
            self.span = None
        self._notify(switched)

    def select_track(self, identifier: str) -> None:
        if self.activate(identifier):
            self.track_picked.emit()

    def activate(self, identifier: str) -> bool:
        """表示の位置を変えずに、操作の対象にする。変わったかを返す。"""
        if identifier == self.track_id:
            return False
        self.track_id, self.selected, self.point = identifier, frozenset(), None
        self._settle()
        self.track_changed.emit()
        self.note_changed.emit()
        return True

    def set_dual(self, dual: bool) -> None:
        """音色とドラムの同時編集を切り替える。覚えているトラックは、そのまま残す。"""
        if dual != self.dual:
            self.dual = dual
            self._settle()
            self.track_changed.emit()

    def release_drum(self) -> None:
        """同時編集で、ドラムを選択から外す。音色のトラックがなければ、外さない。"""
        if not self.dual or not self.tone_id or not self.drum_id:
            return
        active, self.drum_id = self.track_id == self.drum_id, None
        if not active or not self.activate(self.tone_id):
            self.track_changed.emit()

    def select(self, identifiers: Iterable[str], point: int | None = None) -> None:
        """音符、または変化曲線の点を選ぶ。小節の選択とは、同時に使わない。"""
        selected = frozenset(identifiers)
        if selected or point is not None:
            self.set_bars(None)
        if (selected, point) != (self.selected, self.point):
            self.selected, self.point = selected, point
            self.note_changed.emit()

    def set_muted(self, identifier: str, muted: bool) -> None:
        self.muted, self.alone = _with(self.muted, identifier, muted), None
        self.mix_changed.emit()

    def set_soloed(self, identifier: str, soloed: bool) -> None:
        self.soloed, self.alone = _with(self.soloed, identifier, soloed), None
        self.mix_changed.emit()

    def set_alone(self, identifier: str | None) -> None:
        """一覧の消音と単独は変えずに、1 つのトラックだけを鳴らす。None で、一覧の設定に戻す。"""
        if identifier != self.alone:
            self.alone = identifier
            self.mix_changed.emit()

    @property
    def mask(self) -> tuple[frozenset[str], frozenset[str]]:
        """試聴に使う、消音と単独のトラックを返す。"""
        return (frozenset(), frozenset({self.alone})) if self.alone else (self.muted, self.soloed)

    def set_tick(self, tick: float) -> None:
        if tick != self.tick:
            self.tick = tick
            self.tick_changed.emit()

    def set_span(self, span: tuple[int, int] | None) -> None:
        if span != self.span:
            self.span = span
            self.span_changed.emit()

    def set_bars(self, bars: tuple[int, int] | None) -> None:
        """小節単位の編集で使う範囲を選ぶ。None では、音符の編集に戻す。"""
        if bars == self.bars:
            return
        self.bars = bars
        if bars:
            self.select(())
        self.bars_changed.emit()

    def bar_range(self, first: int, last: int) -> tuple[int, int]:
        """小節の範囲の、始まりと終わりの tick を返す。"""
        return self.meters.bar_start(first), self.meters.bar_start(last + 1)

    def set_options(self, show_others: bool | None = None, snap: int | None = None) -> None:
        self.show_others = self.show_others if show_others is None else show_others
        self.snap = self.snap if snap is None else snap
        self.options_changed.emit()

    def clear_highlight(self) -> None:
        if self.highlighted:
            self.highlighted = frozenset()
            self.options_changed.emit()

    def placed(self, tick: float, free: bool = False) -> int:
        """スナップの単位に揃える。曲末より後にも置ける。"""
        unit = 1 if free or not self.snap else self.snap
        return min(max(0, round(tick / unit) * unit), MAXIMUM_TICK)

    def lengthen(self, end: int) -> list[dict[str, Any]]:
        """end までの音符を加えられるよう、指定された曲末を延ばす操作を返す。

        曲末は end がある小節の終わりとする。曲末が自動か、足りている場合は、何もしない。
        """
        length = self.song["length"]
        if length is None or end <= length:
            return []
        value = min(self.meters.bar_end(end), MAXIMUM_TICK)
        return [{"op": "set", "path": "length", "value": value}]

    def snapped(self, tick: float, free: bool = False) -> int:
        """スナップの単位に揃え、曲の範囲に収める。"""
        unit = 1 if free or not self.snap else self.snap
        return min(max(0, round(tick / unit) * unit), self.end)

    def audible(self, identifier: str) -> bool:
        muted, soloed = self.mask
        return identifier in soloed if soloed else identifier not in muted

    def _settle(self) -> None:
        """なくなったトラックを選択から外し、選択中のものを種類ごとに覚える。"""
        kinds = {track["id"]: track["type"] for track in self.song["tracks"]}
        tones = [name for name, kind in kinds.items() if kind != "drum"]
        if self.tone_id not in tones:
            self.tone_id = tones[0] if self.dual and tones else None
        if kinds.get(self.drum_id) != "drum":
            self.drum_id = None
        if self.track_id not in kinds:
            remaining = (self.tone_id or self.drum_id) if self.dual else None
            self.track_id = remaining or next(iter(kinds), None)
        if self.track_id in tones:
            self.tone_id = self.track_id
        elif self.track_id:
            self.drum_id = self.track_id

    def _update(self) -> None:
        song = self.song
        self.end = song_end(song)
        # 音色 ID ごとの、画面に示す名前
        self.tone_names = tone_names(song, self.content.tones)
        self.meters = Meters(song["meters"])
        self.tempos = Tempos(song["tempos"])
        old = getattr(self, "tables", {})
        self.tables: dict[str, NoteTable] = {}
        for track in song["tracks"]:
            table = old.get(track["id"])
            same = table is not None and table.track is track
            self.tables[track["id"]] = table if same else NoteTable(track)

    def _notify(self, switched: bool) -> None:
        for signal in (
            self.song_changed,
            # 同じトラックのままなら、見ている位置を動かさない
            *((self.track_changed, self.track_picked) if switched else ()),
            self.mix_changed,
            self.note_changed,
            self.span_changed,
            self.bars_changed,
            self.tick_changed,
        ):
            signal.emit()


@dataclass
class _Axes:
    tick: float = 0.0
    # 1 tick の幅（画素）
    scale: float = 0.1
    # 表示の上端に当たる、上から数えた鍵の位置
    row: float = 0.0
    height: float = _KEY_HEIGHT
    # 曲を開いたときの 1 tick の幅。ホイールでは、これより狭めない
    opened: float = 0.1
    size: tuple[int, int] = field(default=(800, 400))


class Viewport(QObject):
    """ピアノロールの表示範囲。鍵盤、目盛り、変化の欄と連動させる。"""

    changed = Signal()

    def __init__(self, state: State) -> None:
        super().__init__()
        self._state = state
        self._axes = _Axes()
        state.song_changed.connect(self.move)

    # ---- 換算 ----

    @property
    def scale(self) -> float:
        return self._axes.scale

    @property
    def key_height(self) -> float:
        return self._axes.height

    @property
    def tick(self) -> float:
        return self._axes.tick

    @property
    def row(self) -> float:
        return self._axes.row

    @property
    def ticks(self) -> float:
        """表示している幅（tick）。"""
        return self._axes.size[0] / self._axes.scale

    @property
    def rows(self) -> float:
        return self._axes.size[1] / self._axes.height

    @property
    def maximum_tick(self) -> float:
        """表示の左端にできる最後の位置。続きを書き、曲末を延ばせるよう、余白を取る。"""
        margin = max(40 / self._axes.scale, self.ticks / 2)
        return max(0.0, self._state.end * 1.02 + margin - self.ticks)

    @property
    def maximum_row(self) -> float:
        return max(0.0, KEYS - self.rows)

    def x(self, tick: float) -> float:
        return (tick - self._axes.tick) * self._axes.scale

    def tick_at(self, x: float) -> float:
        return self._axes.tick + x / self._axes.scale

    def y(self, pitch: int) -> float:
        """鍵の行の上端を返す。"""
        return (HIGHEST_NOTE - pitch - self._axes.row) * self._axes.height

    def pitch_at(self, y: float) -> int:
        row = int(self._axes.row + y / self._axes.height)
        return HIGHEST_NOTE - min(max(row, 0), KEYS - 1)

    # ---- 変更 ----

    @property
    def place(self) -> tuple[float, float, float, float, float]:
        axes = self._axes
        return axes.tick, axes.scale, axes.row, axes.height, axes.opened

    def restore(self, place: tuple[float, float, float, float, float]) -> None:
        """place で得た表示範囲に戻す。"""
        tick, self._axes.scale, row, self._axes.height, self._axes.opened = place
        self._move(tick, row)

    def resize(self, width: int, height: int) -> None:
        self._axes.size = (max(1, width), max(1, height))
        self._move(self._axes.tick, self._axes.row)

    def move(self, tick: float | None = None, row: float | None = None) -> None:
        self._move(
            self._axes.tick if tick is None else tick, self._axes.row if row is None else row
        )

    def step_octave(self, direction: int, repeated: bool = False) -> None:
        """縦に 1 オクターブ動かす。direction は、上が -1、下が 1 とする。"""
        row = self._axes.row
        self.move(row=_stepped(row, row + direction * 12, self.maximum_row, repeated))

    def step_bar(self, direction: int, repeated: bool = False) -> None:
        """左端を、前後の小節の先頭に合わせる。direction は、左が -1、右が 1 とする。"""
        tick, meters = self._axes.tick, self._state.meters
        bar = meters.locate(int(tick))[0]
        # 小節の途中から戻る場合は、その小節の先頭に合わせる
        if direction < 0 and tick <= meters.bar_start(bar):
            bar -= 1
        elif direction > 0:
            bar += 1
        target = float(meters.bar_start(bar)) if bar else -1.0
        self.move(tick=_stepped(tick, target, self.maximum_tick, repeated))

    def zoom_bars(self, factor: float, x: float) -> None:
        """x の位置を動かさずに、曲を開いたときの幅から 4 倍までの間で、目盛りの幅を変える。"""
        tick, opened = self.tick_at(x), self._axes.opened
        self._axes.scale = _zoomed(self._axes.scale, factor, opened, opened * _WIDEST)
        self._move(tick - x / self._axes.scale, self._axes.row)

    def zoom_keys(self, factor: float, y: float, standard: bool = False) -> None:
        """y の位置を動かさずに、鍵の高さを変える。standard では、標準の高さから 2 倍までの間とする。"""
        row = self._axes.row + y / self._axes.height
        limits = (_KEY_HEIGHT, _KEY_HEIGHT * _TALLEST) if standard else _KEY_HEIGHTS
        self._axes.height = _zoomed(self._axes.height, factor, *limits)
        self._move(self._axes.tick, row - y / self._axes.height)

    def fit(self) -> None:
        """曲全体の幅を表示する。"""
        self._axes.scale = max(self._fitting(), _NARROWEST / _QUARTER / 20)
        self._move(0, self._axes.row)

    def show_song(self) -> None:
        """曲を開いたときの表示にする。音符のある音域を中央に置く。"""
        bar = self._state.meters.bar_start(2)
        scale = self._axes.size[0] / (bar * 8)
        if any(track["notes"] for track in self._state.song["tracks"]):
            # 短い曲は、全体を幅いっぱいに見せる
            scale = max(scale, self._fitting())
        self._axes.scale = self._axes.opened = min(scale, 0.5)
        # 音符がなければ、旋律を置くことの多い音域にする
        self._move(0, HIGHEST_NOTE - _CENTER_NOTE - self.rows / 2)
        self.show_track()

    def show_track(self) -> None:
        """選択中のトラックの音符か、ドラムの鍵が見えるように、縦の位置を変える。"""
        track = self._state.track
        table = self._state.tables.get(track["id"]) if track else None
        if track is None or table is None:
            return
        pitches = table.pitches.tolist() or [key["key"] for key in track.get("keys", ())]
        if not pitches:
            return
        low, high = min(pitches), max(pitches)
        top, bottom = HIGHEST_NOTE - high, HIGHEST_NOTE - low + 1
        if top < self._axes.row or bottom > self._axes.row + self.rows:
            self._move(self._axes.tick, (top + bottom - self.rows) / 2)

    def follow(self, tick: float) -> None:
        """再生位置が右へ出たら、次の範囲を表示する。"""
        if not self._axes.tick <= tick <= self._axes.tick + self.ticks * 0.95:
            self._move(tick - self.ticks * 0.05, self._axes.row)

    def _fitting(self) -> float:
        return self._axes.size[0] / (self._state.end * 1.02)

    def _move(self, tick: float, row: float) -> None:
        self._axes.tick = min(max(0.0, tick), self.maximum_tick)
        self._axes.row = min(max(0.0, row), self.maximum_row)
        self.changed.emit()


def _zoomed(now: float, factor: float, low: float, high: float) -> float:
    """倍率を掛け、範囲に収める。ほかの操作で範囲の外にあっても、回した向きと逆には変えない。"""
    if factor > 1:
        return min(now * factor, max(now, high))
    return max(now * factor, min(now, low))


def _stepped(now: float, target: float, maximum: float, repeated: bool) -> float:
    """端で一度止め、端からさらに進むと反対の端へ移す。

    キーを押し続けている間（repeated）は、端で止めたままにする。
    """
    if maximum <= 0:
        return now
    if target < now:
        return target if now > 0 else now if repeated else maximum
    return target if now < maximum else now if repeated else 0.0


def _with(names: frozenset[str], name: str, included: bool) -> frozenset[str]:
    return names | {name} if included else names - {name}


def compare(before: Song, after: Song) -> Difference:
    """2 つの曲の、音符の違いを返す。"""

    def notes(song: Song) -> dict[str, tuple[Any, ...]]:
        return {
            note["id"]: (track["id"], *note.values())
            for track in song["tracks"]
            for note in track["notes"]
        }

    old, new = notes(before), notes(after)
    added = new.keys() - old.keys()
    edited = {name for name in new.keys() & old.keys() if new[name] != old[name]}
    changed = frozenset(added | edited)
    return Difference(changed, len(added), len(edited), len(old.keys() - new.keys()))
