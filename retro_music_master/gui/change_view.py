"""音符の強さと、変化曲線の表示と編集。"""

from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QMenu

from retro_music_master.gui.bar_mode import BarMode
from retro_music_master.gui.lanes import LANES, neutral, usable
from retro_music_master.gui.linked import Linked, draw_grid
from retro_music_master.gui.note_actions import NoteActions
from retro_music_master.gui.painting import text_color, track_color
from retro_music_master.gui.state import State, Viewport
from retro_music_master.song.curve import Points, value_at
from retro_music_master.song.document import Note
from retro_music_master.song.fields import TIMBRES

# 音程の曲線の縦の範囲（半音）。小さな揺れも見えるよう、曲線が収まる最も狭いものを使う
_PITCH_RANGES = (1.0, 2.0, 4.0, 8.0, 12.0)
JOIN_LABELS = {"linear": "直線", "step": "階段"}
# 棒や点をつかめる距離（画素）
_REACH = 8


@dataclass
class _Drag:
    """ドラッグの途中の状態。強さでは notes と change、曲線では point と points を使う。"""

    origin: QPointF
    grabbed: Note | None = None
    notes: list[Note] = field(default_factory=list)
    change: int = 0
    point: int | None = None
    points: Points = field(default_factory=list)
    moved: bool = False


class ChangeView(Linked):
    """選択中のトラックの、音符の強さか変化曲線。"""

    def __init__(
        self, state: State, view: Viewport, actions: NoteActions, bar_mode: BarMode
    ) -> None:
        super().__init__(state, view, bar_mode)
        self._actions = actions
        self._kind = "velocity"
        self._drag: _Drag | None = None
        self.setMinimumHeight(50)
        # 小節の範囲の端で、マウスの形を変える
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

    @property
    def kind(self) -> str:
        return self._kind

    @property
    def points(self) -> Points:
        """表示中の曲線の点を返す。"""
        track = self._state.track
        return track.get(self._kind, []) if track and self._kind != "velocity" else []

    @property
    def neutral(self) -> float | None:
        """点がないときの値を返す。"""
        return neutral(self._state.track, self._state.tone, self._kind)

    @property
    def usable(self) -> bool:
        """表示中の曲線が、音に反映されるかを返す。"""
        track = self._state.track
        return track is None or usable(track, self._state.tone, self._kind)

    def set_kind(self, kind: str) -> None:
        self._kind, self._drag = kind, None
        self._state.select(self._state.selected)
        self.refresh()

    # ---- 描画 ----

    def draw(self, painter: QPainter) -> None:
        draw_grid(self, painter, self._state, self._view, {"beat": 0.12, "bar": 0.28})
        low, high = self._range()
        painter.setPen(text_color(self, 0.25))
        for value in (low, (low + high) / 2, high):
            y = self._y(value)
            painter.drawLine(QPointF(0, y), QPointF(self.width(), y))
        for index, track in enumerate(self._state.song["tracks"]):
            if track["id"] == self._state.track_id:
                if self._kind == "velocity":
                    self._draw_velocities(painter, track_color(index))
                elif self._drag is None or not self._drag.moved:
                    color = track_color(index) if self.usable else text_color(self, 0.4)
                    self._draw_curve(painter, color, self.points)
        if self._kind != "velocity":
            font = painter.font()
            font.setPixelSize(10)
            painter.setFont(font)
            painter.setPen(text_color(self, 0.7))
            painter.drawText(QPointF(4, 17), self._label(high))
            painter.drawText(QPointF(4, self.height() - 9), self._label(low))
            if not self.usable:
                text = "この音色では使えないため、音に反映されません。右クリックで点を削除できます"
                painter.drawText(QPointF(70, 17), text)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        drag = self._drag
        if drag is None or not drag.moved:
            return
        painter = QPainter(self)
        color = text_color(self)
        if drag.point is not None:
            self._draw_curve(painter, color, drag.points, drag.point)
            return
        painter.setPen(QPen(color, 2))
        for note in drag.notes:
            x = self._view.x(note["start"]) + 1
            velocity = min(max(note["velocity"] + drag.change, 1), 127)
            painter.drawLine(QPointF(x, self._y(0)), QPointF(x, self._y(velocity)))

    def _label(self, value: float) -> str:
        sign = "+" if self._kind in ("pitch_curve", "pan_curve") else ""
        return f"{value:{sign}g}{LANES[self._kind].unit}"

    def _range(self) -> tuple[float, float]:
        low, high = LANES[self._kind].low, LANES[self._kind].high
        if self._kind == "pitch_curve":
            # 端に届いた点は、次に大きな範囲で表示し、さらに動かせるようにする
            largest = max((abs(point[1]) for point in self.points), default=0)
            high = next((value for value in _PITCH_RANGES if largest < value), high)
            low = -high
        return low, high

    def _y(self, value: float) -> float:
        low, high = self._range()
        return 5 + (high - value) / (high - low) * (self.height() - 10)

    def _value(self, y: float) -> float:
        low, high = self._range()
        value = high - (y - 5) / (self.height() - 10) * (high - low)
        return round(min(max(value, low), high), LANES[self._kind].decimals)

    def _draw_velocities(self, painter: QPainter, color: QColor) -> None:
        view = self._view
        table = self._state.tables[self._state.track_id or ""]
        numbers = table.within(view.tick, view.tick + view.ticks)
        selected = ~table.others(self._state.selected)[numbers]
        for chosen, shade in ((False, color), (True, text_color(self))):
            group = numbers[selected == chosen]
            # 同じ画素に重なる棒は、最も高いものだけを描く
            bars: dict[int, int] = {}
            positions = np.floor((table.starts[group] - view.tick) * view.scale).astype(int)
            velocities = table.velocities[group].tolist()
            for x, velocity in zip(positions.tolist(), velocities, strict=True):
                bars[x] = max(velocity, bars.get(x, 0))
            bottom = self._y(0)
            tops = [(x, self._y(velocity)) for x, velocity in bars.items()]
            painter.setPen(QPen(shade, 2))
            painter.drawLines([QLineF(x + 1, bottom, x + 1, top) for x, top in tops])
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(shade)
            painter.drawRects([QRectF(x - 1, top - 2, 5, 4) for x, top in tops])

    def _draw_curve(
        self, painter: QPainter, color: QColor, points: Points, active: int | None = None
    ) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color, 1.5))
        view, width = self._view, self.width()
        if not points:
            value = self.neutral
            if value is not None:
                if self._kind in TIMBRES:
                    # 音色の値であることを、淡い線で示す
                    color.setAlphaF(0.45)
                    painter.setPen(QPen(color, 1.5, Qt.PenStyle.DashLine))
                painter.drawLine(QPointF(0, self._y(value)), QPointF(width, self._y(value)))
            return
        active = self._state.point if active is None else active
        line = [QPointF(min(0.0, view.x(points[0][0])), self._y(points[0][1]))]
        marks = []
        for index, (tick, value, join) in enumerate(points):
            x, y = view.x(tick), self._y(value)
            following = points[index + 1] if index + 1 < len(points) else None
            end = view.x(following[0]) if following else max(width, x)
            if end < -10:
                # 左に外れた点は、最後の1つだけを残す
                line = []
            line.append(QPointF(x, y))
            if 0 <= x <= width:
                marks.append((QPointF(x, y), index == active))
            if following is None or join == "step":
                line.append(QPointF(end, y))
            if x > width:
                break
        painter.drawPolyline(QPolygonF(line))
        crowded = len(marks) > width / 6
        for point, chosen in marks:
            if chosen:
                painter.setBrush(text_color(self))
                painter.drawEllipse(point, 5, 5)
            elif not crowded:
                painter.setBrush(color)
                painter.drawEllipse(point, 3, 3)

    # ---- マウス ----

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._bar_mode.press(event):
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        position = event.position()
        if self._kind == "velocity":
            note = self._bar_at(position)
            if note is None:
                self._state.select(())
                return
            if note["id"] not in self._state.selected:
                self._state.select({note["id"]})
            self._drag = _Drag(position, note, self._state.selected_notes())
            return
        index = self._point_at(position)
        self._state.select((), index)
        if index is not None:
            self._drag = _Drag(position, point=index, points=self.points)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        drag = self._drag
        if drag is None:
            if not self._bar_mode.move(self, event):
                self.unsetCursor()
            return
        position = event.position()
        if not drag.moved:
            if (position - drag.origin).manhattanLength() < 3:
                return
            drag.moved = True
            self.refresh()
        if drag.grabbed:
            change = self._value(position.y()) - self._value(drag.origin.y())
            drag.change = round(change)
        else:
            free = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
            drag.points = self._moved(drag, position, free)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag is None and self._bar_mode.release(event):
            return
        if event.button() != Qt.MouseButton.LeftButton or self._drag is None:
            return
        drag, self._drag = self._drag, None
        self.refresh()
        if not drag.moved:
            return
        if drag.grabbed:
            self._actions.change_velocity([note["id"] for note in drag.notes], drag.change)
        else:
            self.set_points(drag.points, drag.point)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """曲線に点を加える。"""
        if self._bar_mode.press(event):
            return
        track = self._state.track
        if (
            event.button() != Qt.MouseButton.LeftButton
            or self._kind == "velocity"
            or track is None
            or self._point_at(event.position()) is not None
        ):
            return
        free = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        tick = self._state.snapped(self._view.tick_at(event.position().x()), free)
        others = [point for point in self.points if point[0] != tick]
        added = [tick, self._value(event.position().y()), "linear"]
        points = sorted([*others, added], key=lambda point: point[0])
        self.set_points(points, points.index(added))

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if self._bar_mode.active:
            self._bar_mode.menu(self, event.pos().x()).popup(event.globalPos())
            return
        if self._kind == "velocity" or self._state.track is None:
            return
        index = self._point_at(QPointF(event.pos()))
        self._state.select((), index)
        menu = QMenu(self)
        if index is not None:
            for join, label in JOIN_LABELS.items():
                action = menu.addAction(f"次の点まで{label}でつなぐ")
                action.setCheckable(True)
                action.setChecked(self.points[index][2] == join)
                action.triggered.connect(lambda _=False, join=join: self.change_point(join=join))
            menu.addAction("この点を削除", self.delete_point)
            menu.addSeparator()
        clear = menu.addAction("すべての点を削除", lambda: self.set_points([], None))
        clear.setEnabled(bool(self.points))
        menu.exec(event.globalPos())

    def cancel(self) -> bool:
        drag, self._drag = self._drag, None
        self.refresh()
        return drag is not None

    # ---- 編集 ----

    def set_points(self, points: Points, selected: int | None) -> bool:
        track = self._state.track
        if track is None:
            return False
        path = f"{track['id']}.{self._kind}"
        if self._state.apply([{"op": "set", "path": path, "value": points}]) is None:
            return False
        self._state.select((), selected)
        return True

    def change_point(
        self, tick: int | None = None, value: float | None = None, join: str | None = None
    ) -> bool:
        """選択中の点の、指定した項目だけを変える。"""
        index = self._state.point
        if index is None or index >= len(self.points):
            return False
        old = self.points[index]
        new = [
            old[0] if tick is None else tick,
            old[1] if value is None else value,
            old[2] if join is None else join,
        ]
        points = [*self.points[:index], new, *self.points[index + 1 :]]
        points.sort(key=lambda point: point[0])
        return self.set_points(points, points.index(new))

    def delete_point(self) -> None:
        index = self._state.point
        if index is not None:
            self.set_points([*self.points[:index], *self.points[index + 1 :]], None)

    def add_point_at(self, tick: int) -> None:
        """今の値のまま点を加える。"""
        value = value_at(self.points, tick, self.neutral)
        if value is not None and all(point[0] != tick for point in self.points):
            added = [tick, value, "linear"]
            points = sorted([*self.points, added], key=lambda point: point[0])
            self.set_points(points, points.index(added))

    def _moved(self, drag: _Drag, position: QPointF, free: bool) -> Points:
        """つかんだ点を動かした曲線を返す。前後の点は追い越さない。"""
        index, points = drag.point, self.points
        assert index is not None
        low = points[index - 1][0] + 1 if index else 0
        high = points[index + 1][0] - 1 if index + 1 < len(points) else self._state.end
        tick, value = points[index][0], self._value(position.y())
        if abs(position.x() - drag.origin.x()) >= 3:
            tick = self._state.snapped(self._view.tick_at(position.x()), free)
        new = [min(max(tick, low), max(low, high)), value, points[index][2]]
        return [*points[:index], new, *points[index + 1 :]]

    def _bar_at(self, position: QPointF) -> Note | None:
        """近くにある棒のうち、選択中のもの、高さの近いものの順に選ぶ。"""
        table = self._state.tables.get(self._state.track_id or "")
        if table is None:
            return None
        left, right = (self._view.tick_at(position.x() + reach) for reach in (-_REACH, _REACH))
        first, last = np.searchsorted(table.starts, (left, right))
        notes = table.notes[first:last]

        def distance(note: Note) -> tuple[bool, float, float]:
            x, y = self._view.x(note["start"]), self._y(note["velocity"])
            chosen = note["id"] in self._state.selected
            return not chosen, abs(x - position.x()) // 3, abs(y - position.y())

        return min(notes, key=distance, default=None)

    def _point_at(self, position: QPointF) -> int | None:
        found, nearest = None, _REACH + 1.0
        for index, (tick, value, _) in enumerate(self.points):
            distance = QLineF(QPointF(self._view.x(tick), self._y(value)), position).length()
            if distance < nearest:
                found, nearest = index, distance
        return found
