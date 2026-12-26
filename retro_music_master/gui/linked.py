"""ピアノロールの表示範囲に連動する部品の共通部分。"""

from collections.abc import Iterator

from PySide6.QtCore import QEvent, QLineF, QPointF, Qt
from PySide6.QtGui import QImage, QPainter, QPaintEvent, QPen, QResizeEvent, QWheelEvent
from PySide6.QtWidgets import QWidget

from retro_music_master.gui.bar_mode import BarMode
from retro_music_master.gui.painting import base_color, playhead_color, text_color
from retro_music_master.gui.state import State, Viewport

# 目盛りの線の、最も狭い間隔（画素）
_LINE_GAP = 7
WHEEL_STEP = 120


def grid_lines(state: State, view: Viewport) -> Iterator[tuple[float, str, int]]:
    """表示中の線の位置、種類（bar、beat、snap）、小節番号を返す。"""
    meters = state.meters
    last = view.tick + view.ticks
    bar = meters.locate(int(view.tick))[0]
    start = meters.bar_start(bar)
    # 小節の幅が狭い場合は、線を 2、4、8 …小節ごとに減らす
    width = (meters.bar_start(bar + 1) - start) * view.scale
    step = 1
    while width * step < _LINE_GAP:
        step *= 2
    bar -= (bar - 1) % step
    while (start := meters.bar_start(bar)) <= last:
        yield view.x(start), "bar", bar
        if step == 1 and start < last:
            following = meters.bar_start(bar + 1)
            beats = meters.beats(start, following)
            beat = (following - start) / len(beats)
            if beat * view.scale >= _LINE_GAP:
                for tick in beats[1:]:
                    yield view.x(tick), "beat", bar
            if state.snap and state.snap * view.scale >= _LINE_GAP and state.snap < beat:
                for tick in range(start, following, state.snap):
                    if (tick - start) % beat:
                        yield view.x(tick), "snap", bar
        bar += step


def draw_grid(
    widget: QWidget, painter: QPainter, state: State, view: Viewport, strengths: dict[str, float]
) -> None:
    """縦の線を、種類ごとの濃さでまとめて描く。"""
    lines: dict[str, list[QLineF]] = {kind: [] for kind in strengths}
    for x, kind, _ in grid_lines(state, view):
        if kind in lines:
            lines[kind].append(QLineF(x, 0, x, widget.height()))
    for kind, strength in strengths.items():
        painter.setPen(text_color(widget, strength))
        painter.drawLines(lines[kind])


def draw_playhead(widget: QWidget, painter: QPainter, x: float) -> None:
    # 曲頭と曲末でも、端に隠れないようにする
    x = min(max(x, 1), widget.width() - 1)
    painter.setPen(QPen(playhead_color(widget), 1.5))
    painter.drawLine(QPointF(x, 0), QPointF(x, widget.height()))


class Linked(QWidget):
    """表示範囲に連動する部品。変わらない絵を覚えておき、再生位置だけを描き直す。"""

    def __init__(self, state: State, view: Viewport, bar_mode: BarMode) -> None:
        super().__init__()
        self._state, self._view, self._bar_mode = state, view, bar_mode
        self._picture: QImage | None = None
        self._playhead: float | None = None
        view.changed.connect(self.refresh)
        for signal in (
            state.song_changed,
            state.track_changed,
            state.note_changed,
            state.span_changed,
            state.options_changed,
        ):
            signal.connect(self.refresh)
        state.tick_changed.connect(self._move_playhead)
        for signal in (state.bars_changed, bar_mode.changed):
            signal.connect(self.update)

    def refresh(self) -> None:
        self._picture = None
        self.update()

    def draw(self, painter: QPainter) -> None:
        """再生位置以外を描く。"""
        raise NotImplementedError

    def paintEvent(self, _event: QPaintEvent) -> None:
        if self._picture is None:
            ratio = self.devicePixelRatio()
            size = self.size() * ratio
            self._picture = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
            self._picture.setDevicePixelRatio(ratio)
            self._picture.fill(base_color(self))
            painter = QPainter(self._picture)
            painter.setFont(self.font())
            self.draw(painter)
            painter.end()
        painter = QPainter(self)
        painter.drawImage(0, 0, self._picture)
        self._bar_mode.draw(painter, self.width(), self.height())
        x = self._view.x(self._state.tick)
        self._playhead = x
        if -2 <= x <= self.width() + 2:
            draw_playhead(self, painter, x)

    def resizeEvent(self, event: QResizeEvent) -> None:
        self.refresh()
        super().resizeEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        # 覚えた絵には前の配色が残るため、描き直す
        if event.type() == QEvent.Type.PaletteChange:
            self.refresh()
        super().changeEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        """ホイールで縦、Shift で横へ動かす。Ctrl で横、Ctrl＋Shift で縦の倍率を変える。"""
        delta = event.angleDelta()
        steps = (delta.y() or delta.x()) / WHEEL_STEP
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        position = event.position()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if shift:
                self._view.zoom_keys(1.15**steps, position.y())
            else:
                self._view.zoom_bars(1.25**steps, position.x())
        elif shift or (delta.x() and not delta.y()):
            self._view.move(tick=self._view.tick - steps * self._view.ticks * 0.1)
        else:
            self._view.move(row=self._view.row - steps * 4)
        event.accept()

    def _move_playhead(self) -> None:
        x = self._view.x(self._state.tick)
        for position in (x, self._playhead):
            if position is not None:
                self.update(int(position) - 3, 0, 7, self.height())
