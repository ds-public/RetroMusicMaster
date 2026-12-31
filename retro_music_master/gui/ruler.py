"""小節番号、テンポ、拍子、ループ開始点の目盛りと、その編集。"""

import math
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from retro_music_master.gui.bar_mode import BarMode
from retro_music_master.gui.dialogs import ask_meter, ask_tempo
from retro_music_master.gui.linked import WHEEL_STEP, Linked, grid_lines
from retro_music_master.gui.painting import accent_color, text_color
from retro_music_master.gui.state import State, Viewport
from retro_music_master.song.document import automatic_end
from retro_music_master.song.fields import TEMPO_FIELDS, Number
from retro_music_master.song.timing import Meters

RULER_HEIGHT = 46
# 鍵盤の上のテンポの欄の高さ
_TEMPO_HEIGHT = 21
# テンポを変える手を止めてから、曲に反映するまでの時間（ミリ秒）
_TEMPO_DELAY = 250
_LABEL_GAP = 44
# 小節の選択を始める長押しの時間（ミリ秒）
_HOLD_TIME = 750
_DRAG_DISTANCE = 5
# 範囲の端に付けるつまみの幅と、その外側でもつかめる幅
_HANDLE_WIDTH = 10
_HANDLE_MARGIN = 6


@dataclass(frozen=True)
class _Mark:
    """下の段に描いた印。kind は tempos、meters、loop_start のいずれかとする。"""

    kind: str
    tick: int
    area: QRectF


class Ruler(Linked):
    """クリックで再生位置を移動し、ドラッグで範囲を選ぶ。範囲の両端と下の段の印は、動かして値を変えられる。

    右ボタンは、クリックでメニューを出し、ドラッグで表示を左右に動かす。長押しは、どちらのボタンでも小節を選ぶ。
    """

    seek_requested = Signal(float)

    def __init__(self, state: State, view: Viewport, bar_mode: BarMode) -> None:
        super().__init__(state, view, bar_mode)
        self.setFixedHeight(RULER_HEIGHT)
        self.setToolTip(
            "クリックで再生位置を移動、ドラッグで繰り返す範囲を選びます\n"
            "範囲の両端のつまみをドラッグすると、開始位置と終了位置を変えられます\n"
            "左右どちらかのボタンの長押しで、小節を選びます。選んだ小節は、移動、複製、コピー、削除ができます\n"
            "ホイールで、目盛りの幅を変えられます\n"
            "最後の音符より後の小節をダブルクリックすると、その小節までを再生します\n"
            "右クリックで、テンポ、拍子、ループ開始点、曲末を編集します\n"
            "右ボタンのドラッグで、表示する位置を左右に動かします"
        )
        # 右ボタンは、離すまでメニュー、長押し、表示の移動のどれになるかが決まらない
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self._origin: int | None = None
        self._start_x = 0.0
        # 右ボタンを押した位置と、そこにあった tick
        self._grab: tuple[QPointF, float] | None = None
        self._dragged = False
        self._marks: list[_Mark] = []
        # 動かしている印と、その移動先
        self._mark: _Mark | None = None
        self._target = 0
        # 動かしている範囲の端（0 が開始、1 が終了）、つかんだ位置とのずれ、動かす前の範囲
        self._edge: int | None = None
        self._offset = 0.0
        self._before: tuple[int, int] | None = None
        # 押す前の再生位置。ダブルクリックの 1 回目で動いた分を戻す
        self._tick = 0.0
        self._hold = QTimer(self, singleShot=True, interval=_HOLD_TIME)
        self._hold.timeout.connect(self._select_bar)
        # 選んだ小節の番号を、つまみに隠れない位置へ動かす
        state.bars_changed.connect(self.refresh)
        self.setMouseTracking(True)

    # ---- 描画 ----

    def draw(self, painter: QPainter) -> None:
        state, view = self._state, self._view
        middle = self.height() / 2
        if state.span:
            left, right = (view.x(tick) for tick in state.span)
            area = QRectF(left, 0, right - left, self.height())
            painter.fillRect(area, accent_color(self, 0.3))
        labeled = -math.inf
        for x, kind, bar in grid_lines(state, view):
            if kind == "bar":
                painter.setPen(text_color(self, 0.35))
                painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
                if x - labeled >= _LABEL_GAP:
                    painter.setPen(text_color(self))
                    # 範囲の開始のつまみに隠れないようにする
                    starts = [state.span[0]] if state.span else []
                    starts += [state.bar_range(*state.bars)[0]] if state.bars else []
                    hidden = any(abs(view.x(start) - x) < 4 for start in starts)
                    self._text(painter, x + (_HANDLE_WIDTH + 3 if hidden else 4), 0, str(bar))
                    labeled = x
            elif kind == "beat":
                painter.setPen(text_color(self, 0.25))
                painter.drawLine(QPointF(x, middle - 6), QPointF(x, middle))
        painter.setPen(text_color(self, 0.2))
        painter.drawLine(QPointF(0, middle), QPointF(self.width(), middle))
        self._draw_marks(painter, middle)
        self._draw_handles(painter, middle)

    def _draw_marks(self, painter: QPainter, middle: float) -> None:
        song, view = self._state.song, self._view
        # 曲頭のテンポは、鍵盤の上のテンポの欄で示す
        items = [
            (item["start"], 1, "tempos", f"♩={item['bpm']:g}")
            for item in song["tempos"]
            if item["start"]
        ]
        items += [
            (item["start"], 2, "meters", f"{item['beats']}/{item['unit']}")
            for item in song["meters"]
        ]
        if song["loop_start"] is not None:
            items.append((song["loop_start"], 0, "loop_start", "ループ"))
        self._marks = []
        end, metrics = -math.inf, painter.fontMetrics()
        for tick, _, kind, text in sorted(items):
            x = view.x(tick)
            if not -200 <= x <= self.width() or tick > self._state.end:
                continue
            same = self._marks and self._marks[-1].tick == tick
            left = end + 8 if same else x + 4
            if kind == "loop_start":
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(accent_color(self))
                flag = [(x, middle + 3), (x + 9, middle + 8), (x, middle + 13)]
                painter.drawPolygon(QPolygonF([QPointF(*point) for point in flag]))
                left = x + 12
                if left < end:
                    # 文字を省く場合も、旗はつかめるようにする
                    self._marks.append(_Mark(kind, tick, QRectF(x, middle, 12, middle)))
            # 重なって読めなくなる場合は、後の文字を省く
            if left < end:
                continue
            width = metrics.horizontalAdvance(text)
            painter.setPen(text_color(self))
            self._text(painter, left, middle, text)
            start = x if kind == "loop_start" else left
            area = QRectF(start, middle, left + width - start, middle)
            self._marks.append(_Mark(kind, tick, area))
            end = left + width

    def _draw_handles(self, painter: QPainter, middle: float) -> None:
        """範囲の両端に、内側へ張り出したつまみを描く。"""
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = accent_color(self)
        for edge, area in enumerate(self._handles()):
            x = area.left() if edge == 0 else area.right()
            painter.setPen(QPen(color, 2))
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(area.adjusted(0, 1, 0, -1), 2, 2)
            painter.setPen(QPen(self.palette().highlightedText().color(), 1))
            for shift in (-1.5, 1.5):
                line = area.center().x() + shift
                painter.drawLine(QPointF(line, middle * 0.3), QPointF(line, middle * 0.7))
        painter.restore()

    def _handles(self) -> tuple[QRectF, ...]:
        """範囲の両端のつまみの場所を返す。狭い範囲では、重ならないように幅を縮める。"""
        if not self._state.span:
            return ()
        left, right = (self._view.x(tick) for tick in self._state.span)
        width = min(_HANDLE_WIDTH, (right - left) / 2)
        height = self.height() / 2
        return QRectF(left, 0, width, height), QRectF(right - width, 0, width, height)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self._mark and self._dragged:
            x = self._view.x(self._target)
            painter = QPainter(self)
            painter.setPen(QPen(accent_color(self), 2))
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))

    def _text(self, painter: QPainter, x: float, y: float, text: str) -> None:
        area = QRectF(x, y, 400, self.height() / 2)
        painter.drawText(area, Qt.AlignmentFlag.AlignVCenter, text)

    # ---- マウス ----

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.buttons() != event.button():
            # もう一方のボタンを押している間は、始めない
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._press_right(event.position())
            return
        if self._bar_mode.press(event) or event.button() != Qt.MouseButton.LeftButton:
            return
        self._start_x, self._dragged = event.position().x(), False
        self._tick = self._state.tick
        self._mark = self._mark_at(event.position())
        edge = None if self._mark else self._edge_at(event.position())
        if self._mark:
            self._target = self._mark.tick
        else:
            self._origin = self._snapped(event)
        if edge is not None and self._state.span:
            self._edge, self._before = edge, self._state.span
            self._offset = self._view.x(self._before[edge]) - self._start_x
        elif self._mark is None:
            self._hold.start()

    def _select_bar(self) -> None:
        """長押しした小節を選ぶ。再生位置の移動と、繰り返す範囲の選択は取りやめる。"""
        button = Qt.MouseButton.RightButton if self._grab else Qt.MouseButton.LeftButton
        self._origin, self._grab = None, None
        self._bar_mode.begin(self._bar_mode.bar_at(self._start_x), self._start_x, button)

    def _press_right(self, position: QPointF) -> None:
        self._start_x, self._dragged = position.x(), False
        self._grab = position, self._view.tick_at(position.x())
        # 長押しできる場所は、左ボタンと同じにする
        over = self._mark_at(position) is not None or self._edge_at(position) is not None
        if not self._bar_mode.active and not over:
            self._hold.start()

    def _scroll(self, position: QPointF) -> None:
        """右ボタンでつかんだ場所がマウスに付いてくるように、表示を左右に動かす。"""
        assert self._grab
        start, tick = self._grab
        if not self._dragged:
            if (position - start).manhattanLength() < _DRAG_DISTANCE:
                return
            self._dragged = True
            self._hold.stop()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self._view.move(tick=tick - position.x() / self._view.scale)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._grab:
            self._scroll(event.position())
            return
        if self._bar_mode.move(self, event):
            return
        if self._origin is None and self._mark is None:
            over = not self._mark_at(event.position()) and self._edge_at(event.position()) is not None
            self.setCursor(Qt.CursorShape.SizeHorCursor if over else Qt.CursorShape.ArrowCursor)
            return
        if abs(event.position().x() - self._start_x) >= _DRAG_DISTANCE:
            self._dragged = True
            self._hold.stop()
        if not self._dragged:
            return
        if self._mark:
            self._target = self._destination(self._mark, event)
            self.update()
            return
        if self._edge is not None:
            self._move_edge(event)
            return
        position = self._snapped(event)
        if position != self._origin:
            start, end = sorted((self._origin or 0, position))
            self._state.set_span((start, end))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._grab:
            if event.button() == Qt.MouseButton.RightButton:
                self._hold.stop()
                (start, _), self._grab = self._grab, None
                if self._dragged:
                    self.unsetCursor()
                else:
                    self._menu(start).popup(event.globalPosition().toPoint())
            return
        if self._bar_mode.release(event) or event.button() != Qt.MouseButton.LeftButton:
            return
        self._hold.stop()
        mark, self._mark = self._mark, None
        if mark:
            self.update()
            if self._dragged and self._target != mark.tick:
                self._move_mark(mark, self._target)
            return
        if self._origin is None:
            return
        position, self._origin = self._origin, None
        edge, self._edge = self._edge, None
        span = self._state.span
        if edge == 1 and self._dragged and span and span[0] <= self._state.tick < span[1]:
            # 終了位置だけを変えたときは、聴いている位置を保つ
            return
        if self._dragged:
            position = span[0] if span else position
        elif span and not span[0] <= position < span[1]:
            # 範囲の外をクリックすると、範囲の指定をやめる
            self._state.set_span(None)
        self.seek_requested.emit(float(position))

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._grab or event.button() == Qt.MouseButton.RightButton:
            self.mousePressEvent(event)
            return
        if self._bar_mode.press(event):
            return
        mark = self._mark_at(event.position())
        if mark and mark.kind == "tempos":
            self.edit_tempo(mark.tick)
        elif mark and mark.kind == "meters":
            self.edit_meter(mark.tick)
        elif not self._extend(event):
            self.mousePressEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        """ホイールだけなら目盛りの幅を変える。キーを押している場合は、ほかの部品と同じにする。"""
        steps = event.angleDelta().y() / WHEEL_STEP
        if event.modifiers() != Qt.KeyboardModifier.NoModifier or not steps:
            super().wheelEvent(event)
            return
        self._view.zoom_bars(1.25**steps, event.position().x())
        event.accept()

    def _menu(self, position: QPointF) -> QMenu:
        """右クリックのメニューを作る。"""
        if self._bar_mode.active:
            return self._bar_mode.menu(self, position.x())
        state = self._state
        mark = self._mark_at(position)
        tick = mark.tick if mark else state.snapped(self._view.tick_at(position.x()))
        bar = state.meters.bar_start(state.meters.locate(tick)[0])
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        place = state.meters.text(tick)
        menu.addAction(f"テンポを設定（{place}）…", lambda: self.edit_tempo(tick))
        menu.addAction(f"拍子を設定（{state.meters.text(bar)}）…", lambda: self.edit_meter(bar))
        loop = menu.addAction(f"ループ開始点にする（{place}）", lambda: self.set_loop(tick))
        loop.setEnabled(tick < state.end)
        menu.addSeparator()
        for kind, label in (("tempos", "テンポ"), ("meters", "拍子")):
            if any(item["start"] == tick for item in state.song[kind]) and tick:
                action = menu.addAction(f"{label}の変更を削除（{place}）")
                action.triggered.connect(lambda _=False, kind=kind: self.remove(kind, tick))
        if state.song["loop_start"] is not None:
            menu.addAction("ループをなくす", lambda: self.set_loop(None))
        menu.addAction(f"曲末にする（{place}）", lambda: self._set("length", tick)).setEnabled(
            tick > 0
        )
        if state.song["length"] is not None:
            menu.addAction("曲末を自動にする", lambda: self._set("length", None))
        menu.addSeparator()
        # スナップで隣の小節に移らないよう、押した場所から求める
        pointed = self._bar_mode.bar_at(position.x())
        menu.addAction("この小節を選択", lambda: self._bar_mode.select(pointed))
        return menu

    def cancel(self) -> bool:
        self._hold.stop()
        active = any(item is not None for item in (self._mark, self._origin, self._grab))
        if self._grab and self._dragged:
            self.unsetCursor()
        if self._edge is not None and self._dragged:
            self._state.set_span(self._before)
        self._mark, self._origin, self._edge, self._grab = None, None, None, None
        self.update()
        return active

    # ---- 編集 ----

    def edit_tempo(self, tick: int) -> None:
        items = self._state.song["tempos"]
        active = [item for item in items if item["start"] <= tick][-1]
        bpm = ask_tempo(self, self._state.meters.text(tick), active["bpm"])
        if bpm is not None:
            self._set_item("tempos", {"start": tick, "bpm": bpm})

    def edit_meter(self, tick: int) -> None:
        items = self._state.song["meters"]
        active = [item for item in items if item["start"] <= tick][-1]
        meter = ask_meter(self, self._state.meters.text(tick), active["beats"], active["unit"])
        if meter:
            self._set_item("meters", {"start": tick, "beats": meter[0], "unit": meter[1]})

    def _extend(self, event: QMouseEvent) -> bool:
        """最後の音符がある小節より後なら、その小節の終わりを曲末にする。対象の場所だったかを返す。"""
        state = self._state
        tick = int(self._view.tick_at(event.position().x()))
        if event.button() != Qt.MouseButton.LeftButton or tick < automatic_end(state.song):
            return False
        end = state.meters.bar_start(state.meters.locate(tick)[0] + 1)
        before = self._tick
        if end != state.end:
            self._set("length", end)
        # 1 回目のクリックで曲末へ移った再生位置を、元に戻す
        self.seek_requested.emit(min(before, float(state.end)))
        return True

    def set_loop(self, tick: int | None) -> None:
        self._set("loop_start", tick)

    def remove(self, kind: str, tick: int) -> None:
        self._set(kind, [item for item in self._state.song[kind] if item["start"] != tick])

    def _set_item(self, kind: str, item: dict[str, float]) -> None:
        others = [other for other in self._state.song[kind] if other["start"] != item["start"]]
        self._set(kind, sorted([*others, item], key=lambda value: value["start"]))

    def _set(self, path: str, value: object) -> None:
        self._state.apply([{"op": "set", "path": path, "value": value}])

    def _move_mark(self, mark: _Mark, tick: int) -> None:
        if mark.kind == "loop_start":
            self.set_loop(tick)
            return
        items = [
            {**item, "start": tick} if item["start"] == mark.tick else item
            for item in self._state.song[mark.kind]
        ]
        self._set(mark.kind, sorted(items, key=lambda item: item["start"]))

    def _destination(self, mark: _Mark, event: QMouseEvent) -> int:
        if mark.kind != "loop_start" and mark.tick == 0:
            # 曲頭のテンポと拍子は動かせない
            return 0
        if mark.kind != "meters":
            return self._snapped(event)
        others = [item for item in self._state.song["meters"] if item["start"] != mark.tick]
        meters = Meters(others)
        tick = max(0, round(self._view.tick_at(event.position().x())))
        bar = meters.locate(tick)[0]
        starts = (meters.bar_start(bar), meters.bar_start(bar + 1))
        return min(starts, key=lambda start: abs(start - tick))

    def _mark_at(self, position: QPointF) -> _Mark | None:
        marks = reversed(self._marks)
        return next((mark for mark in marks if mark.area.contains(position)), None)

    def _edge_at(self, position: QPointF) -> int | None:
        """つまみの上なら、範囲のどちらの端かを返す。"""
        outside = (-_HANDLE_MARGIN, _HANDLE_MARGIN)
        for edge, area in enumerate(self._handles()):
            left, right = (outside[0], 0) if edge == 0 else (0, outside[1])
            if area.adjusted(left, 0, right, 0).contains(position):
                return edge
        return None

    def _move_edge(self, event: QMouseEvent) -> None:
        """範囲の端を動かす。反対の端は越えず、スナップの単位の長さを残す。"""
        state = self._state
        if not state.span:
            return
        tick = self._snapped(event, self._offset)
        start, end = state.span
        length = 1 if self._free(event) else state.snap or 1
        if self._edge == 0:
            start = max(0, min(tick, end - length))
        else:
            end = min(state.end, max(tick, start + length))
        state.set_span((start, end))

    @staticmethod
    def _free(event: QMouseEvent) -> bool:
        return bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)

    def _snapped(self, event: QMouseEvent, offset: float = 0) -> int:
        tick = self._view.tick_at(event.position().x() + offset)
        return self._state.snapped(tick, self._free(event))


class TempoBox(QWidget):
    """再生位置で使っているテンポを、ボタンとホイールで変える欄。値のダブルクリックでは、数値で入力する。

    続けて変えている間は表示だけを変え、手を止めたときに 1 回の編集として確定する。
    """

    def __init__(self, state: State) -> None:
        super().__init__()
        self._state = state
        # 確定していないテンポの、変更点の位置と値
        self._pending: tuple[int, float] | None = None
        self._turned = 0
        self._timer = QTimer(self, singleShot=True, interval=_TEMPO_DELAY)
        self._timer.timeout.connect(self.flush)
        self.minus, self.plus = QToolButton(), QToolButton()
        self.value = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        line = QHBoxLayout(self)
        line.setContentsMargins(2, 0, 2, 0)
        line.setSpacing(0)
        line.addWidget(QLabel("♩"))
        for button, text, step in ((self.minus, "−", -1), (self.plus, "＋", 1)):
            button.setText(text)
            button.setFixedSize(18, 18)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setAutoRepeat(True)
            button.setStyleSheet("padding: 0; margin: 0;")
            button.clicked.connect(lambda _=False, step=step: self.change(step))
            if step > 0:
                line.addWidget(self.value, 1)
            line.addWidget(button)
        for signal in (state.song_changed, state.tick_changed):
            signal.connect(self._show)
        self._show()

    def change(self, amount: float) -> None:
        start, bpm = self._pending or self._active()
        field = TEMPO_FIELDS["bpm"]
        assert isinstance(field, Number)
        value = round(min(max(bpm + amount, field.minimum), field.maximum), field.digits)
        self._pending = start, value
        self._timer.start()
        self._show()

    def flush(self) -> None:
        """確定していない変更があれば、曲に反映する。断られた場合は、元の値の表示に戻す。"""
        self._timer.stop()
        pending, self._pending = self._pending, None
        if pending is None:
            return
        start, bpm = pending
        tempos = [
            {**item, "bpm": bpm} if item["start"] == start else item
            for item in self._state.song["tempos"]
        ]
        if tempos != self._state.song["tempos"]:
            self._state.apply([{"op": "set", "path": "tempos", "value": tempos}])
        self._show()

    def wheelEvent(self, event: QWheelEvent) -> None:
        # 細かく回るホイールでは、1 目盛り分がたまるまで待つ
        self._turned += event.angleDelta().y()
        steps = int(self._turned / WHEEL_STEP)
        self._turned -= steps * WHEEL_STEP
        if steps:
            self.change(steps)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # ボタンの間を押しても、再生位置を曲頭に戻さない
        event.accept()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        event.accept()
        over = self.value.geometry().contains(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and over:
            self.edit()

    def edit(self) -> None:
        """設定画面で、再生位置で使っているテンポを変える。"""
        self.flush()
        start, bpm = self._active()
        value = ask_tempo(self, self._state.meters.text(start), bpm)
        if value is not None:
            self._pending = start, value
            self.flush()

    def leaveEvent(self, event: QEvent) -> None:
        self._turned = 0
        self.flush()
        super().leaveEvent(event)

    def _active(self) -> tuple[int, float]:
        """再生位置で使っているテンポの、変更点の位置と値を返す。"""
        items = self._state.song["tempos"]
        item = [item for item in items if item["start"] <= self._state.tick][-1]
        return item["start"], item["bpm"]

    def _show(self) -> None:
        start, bpm = self._active()
        if self._pending and self._pending[0] != start:
            # 再生が次のテンポへ進んだ場合は、変えていた方を先に確定する
            self.flush()
            start, bpm = self._active()
        if self._pending:
            bpm = self._pending[1]
        field = TEMPO_FIELDS["bpm"]
        assert isinstance(field, Number)
        self.value.setText(f"{round(bpm, 1):g}")
        self.minus.setEnabled(bpm > field.minimum)
        self.plus.setEnabled(bpm < field.maximum)


class Corner(QWidget):
    """目盛りの左の空き。上の段のクリックで、選んだ範囲を保ったまま再生位置を曲頭にする。

    下の段には、目盛りのテンポの印と高さを揃えて、テンポの欄を置く。
    """

    clicked = Signal()

    def __init__(self, state: State) -> None:
        super().__init__()
        self.setToolTip("クリックで、再生位置を曲の始めに戻します")
        self.tempo = TempoBox(state)
        self.tempo.setFixedHeight(_TEMPO_HEIGHT)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, RULER_HEIGHT - _TEMPO_HEIGHT, 0, 0)
        layout.addWidget(self.tempo)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
