"""小節番号、テンポ、拍子、ループ開始点の目盛りと、その編集。"""

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QContextMenuEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QMenu

from retro_music_master.gui.dialogs import ask_meter, ask_tempo
from retro_music_master.gui.linked import Linked, grid_lines
from retro_music_master.gui.painting import accent_color, text_color
from retro_music_master.gui.state import State, Viewport
from retro_music_master.song.timing import Meters

RULER_HEIGHT = 46
_LABEL_GAP = 44
_DRAG_DISTANCE = 5


@dataclass(frozen=True)
class _Mark:
    """下の段に描いた印。kind は tempos、meters、loop_start のいずれかとする。"""

    kind: str
    tick: int
    area: QRectF


class Ruler(Linked):
    """クリックで再生位置を移動し、ドラッグで範囲を選ぶ。下の段の印は、動かして値を変えられる。"""

    seek_requested = Signal(float)

    def __init__(self, state: State, view: Viewport) -> None:
        super().__init__(state, view)
        self.setFixedHeight(RULER_HEIGHT)
        self.setToolTip(
            "クリックで再生位置を移動、ドラッグで繰り返す範囲を選びます\n"
            "右クリックで、テンポ、拍子、ループ開始点を編集します"
        )
        self._origin: int | None = None
        self._start_x = 0.0
        self._dragged = False
        self._marks: list[_Mark] = []
        # 動かしている印と、その移動先
        self._mark: _Mark | None = None
        self._target = 0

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
                    self._text(painter, x + 4, 0, str(bar))
                    labeled = x
            elif kind == "beat":
                painter.setPen(text_color(self, 0.25))
                painter.drawLine(QPointF(x, middle - 6), QPointF(x, middle))
        painter.setPen(text_color(self, 0.2))
        painter.drawLine(QPointF(0, middle), QPointF(self.width(), middle))
        self._draw_marks(painter, middle)

    def _draw_marks(self, painter: QPainter, middle: float) -> None:
        song, view = self._state.song, self._view
        items = [(item["start"], 1, "tempos", f"♩={item['bpm']:g}") for item in song["tempos"]]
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
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._start_x, self._dragged = event.position().x(), False
        self._mark = self._mark_at(event.position())
        if self._mark:
            self._target = self._mark.tick
        else:
            self._origin = self._snapped(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._origin is None and self._mark is None:
            return
        if abs(event.position().x() - self._start_x) >= _DRAG_DISTANCE:
            self._dragged = True
        if not self._dragged:
            return
        if self._mark:
            self._target = self._destination(self._mark, event)
            self.update()
            return
        position = self._snapped(event)
        if position != self._origin:
            start, end = sorted((self._origin or 0, position))
            self._state.set_span((start, end))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        mark, self._mark = self._mark, None
        if mark:
            self.update()
            if self._dragged and self._target != mark.tick:
                self._move_mark(mark, self._target)
            return
        if self._origin is None:
            return
        position, self._origin = self._origin, None
        span = self._state.span
        if self._dragged:
            position = span[0] if span else position
        elif span and not span[0] <= position < span[1]:
            # 範囲の外をクリックすると、範囲の指定をやめる
            self._state.set_span(None)
        self.seek_requested.emit(float(position))

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        mark = self._mark_at(event.position())
        if mark and mark.kind == "tempos":
            self.edit_tempo(mark.tick)
        elif mark and mark.kind == "meters":
            self.edit_meter(mark.tick)
        else:
            self.mousePressEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        state = self._state
        mark = self._mark_at(QPointF(event.pos()))
        tick = mark.tick if mark else state.snapped(self._view.tick_at(event.pos().x()))
        bar = state.meters.bar_start(state.meters.locate(tick)[0])
        menu = QMenu(self)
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
        menu.exec(event.globalPos())

    def cancel(self) -> bool:
        active = self._mark is not None or self._origin is not None
        self._mark, self._origin = None, None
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

    def _snapped(self, event: QMouseEvent) -> int:
        free = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        return self._state.snapped(self._view.tick_at(event.position().x()), free)
