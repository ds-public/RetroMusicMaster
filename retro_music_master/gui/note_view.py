"""音符の表示と、マウスでの編集。"""

import math
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QEvent, QLineF, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QImage,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import QMenu

from retro_music_master.gui.bar_mode import BarMode
from retro_music_master.gui.linked import Linked, draw_grid
from retro_music_master.gui.note_actions import NO_TRACK, NoteActions, placed
from retro_music_master.gui.painting import (
    BLACK_KEYS,
    NoteLayers,
    accent_color,
    drum_color,
    shade_color,
    text_color,
    track_color,
)
from retro_music_master.gui.state import KEYS, NoteTable, Placement, State, Viewport, can_place
from retro_music_master.song.document import Note

# 音符の右端として長さを変えられる幅と、ドラッグとみなす距離（画素）
_EDGE = 8
_DRAG_DISTANCE = 4
# 枠で示す音符の数。これより多い場合は色だけで示す
_MAXIMUM_OUTLINES = 1000
# 滑りとレガートの印を描く、見えている音符の数の上限。これより多いと、印は小さくて見分けられない
_MAXIMUM_MARKS = 3000
# 同時編集で、下の音色の音符が見えるよう、ドラムの音符の上下に空ける割合
_DRUM_INSET = 0.2
# 編集中のトラックの音符の濃さ。目盛りの線が透けて見えるようにする
_OPACITY = 0.8
_CHANGED = QColor("#f5a524")
_INVALID = QColor("#e5484d")
# 反映されない滑りとレガートの色
_IGNORED = "#8a8a8a"


@dataclass
class _Drag:
    """ドラッグの途中の状態。kind は create、move、copy、resize、band、scroll、menu の
    いずれかとする。

    範囲選択の band、表示を動かす scroll、小節の選択中の menu は右ボタン、ほかは左ボタンで行う。
    """

    kind: str
    origin: QPointF
    tick: float
    pitch: int
    grabbed: Note | None = None
    notes: list[Note] = field(default_factory=list)
    # 範囲選択に加える、元の選択
    kept: frozenset[str] = frozenset()
    moved: bool = False
    ticks: int = 0
    semitones: int = 0
    placements: list[Placement] = field(default_factory=list)
    valid: bool = True
    corner: QPointF | None = None
    # scroll で、押した場所に当たる縦の位置
    row: float = 0.0

    @property
    def right(self) -> bool:
        return self.kind in ("band", "scroll", "menu")


class NoteView(Linked):
    """編集中のトラックを濃く、ほかのトラックを淡く描く。

    編集できるのは選択中のトラックだけとし、音色とドラムの同時編集では、音色の上にドラムを重ねる。
    """

    hovered = Signal(float, int)
    left = Signal()

    def __init__(
        self, state: State, view: Viewport, actions: NoteActions, bar_mode: BarMode
    ) -> None:
        super().__init__(state, view, bar_mode)
        self._actions = actions
        self._drag: _Drag | None = None
        # マウスの位置。表示が動いたときに、重なっている音の高さを知らせ直す
        self._pointer: QPointF | None = None
        view.changed.connect(self._report_pointer)
        self.setMouseTracking(True)
        # 右ボタンは、範囲選択と、表示を動かす操作に使う
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMinimumSize(300, 120)

    # ---- 描画 ----

    def draw(self, painter: QPainter) -> None:
        state, view = self._state, self._view
        width, height = self.width(), self.height()
        self._draw_rows(painter)
        draw_grid(self, painter, state, view, {"snap": 0.06, "beat": 0.14, "bar": 0.32})
        for image in self._draw_notes():
            painter.drawImage(0, 0, image)
        self._draw_marks(painter)
        self._draw_outlines(painter)
        if state.span:
            left, right = (view.x(tick) for tick in state.span)
            painter.fillRect(QRectF(left, 0, right - left, height), accent_color(self, 0.1))
        end = view.x(state.end)
        if end < width:
            painter.fillRect(QRectF(end, 0, width - end, height), shade_color(self, 0.18))
        if state.song["loop_start"] is not None:
            painter.setPen(QPen(accent_color(self), 1, Qt.PenStyle.DashLine))
            for x in (view.x(state.song["loop_start"]), end):
                painter.drawLine(QPointF(x, 0), QPointF(x, height))

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        drag = self._drag
        if drag is None or not drag.moved:
            return
        painter = QPainter(self)
        if drag.kind == "band" and drag.corner:
            painter.setPen(accent_color(self))
            painter.setBrush(accent_color(self, 0.2))
            painter.drawRect(QRectF(drag.origin, drag.corner).normalized())
        if drag.right:
            return
        color = self._color() if drag.valid else QColor(_INVALID)
        painter.setPen(QPen(text_color(self), 1.5))
        painter.setBrush(color)
        for note in drag.placements:
            painter.drawRect(
                self._area(note.start, note.length, note.pitch, self._thin(self._state.track_id))
            )

    def _area(self, start: int, length: int, pitch: int, thin: bool = False) -> QRectF:
        view = self._view
        inset = view.key_height * _DRUM_INSET if thin else 0
        top, height = view.y(pitch) + inset, view.key_height - 1 - inset * 2
        return QRectF(view.x(start), top, length * view.scale, max(height, 1))

    def _thin(self, identifier: str | None) -> bool:
        """同時編集のドラムとして、細く描くかを返す。"""
        editable = self._state.editable
        return len(editable) == 2 and identifier == editable[1]

    def _color(self) -> QColor:
        names = [track["id"] for track in self._state.song["tracks"]]
        return track_color(names.index(self._state.track_id))

    def _draw_rows(self, painter: QPainter) -> None:
        track, view = self._state.track, self._view
        rows = self._state.drum_rows
        drum = track is not None and track["type"] == "drum" and not rows
        if rows:
            tint = drum_color(self._state)
            tint.setAlphaF(0.2)
        assigned = {key["key"] for key in track["keys"]} if track and drum else set()
        for pitch in range(view.pitch_at(self.height()), view.pitch_at(0) + 1):
            area = QRectF(0, view.y(pitch), self.width(), view.key_height)
            if drum:
                if pitch not in assigned:
                    painter.fillRect(area, shade_color(self, 0.16))
            elif pitch % 12 in BLACK_KEYS:
                painter.fillRect(area, text_color(self, 0.06))
            if pitch in rows:
                painter.fillRect(area, tint)
            if pitch % 12 == 0:
                painter.setPen(text_color(self, 0.2))
                painter.drawLine(area.bottomLeft(), area.bottomRight())

    def _draw_notes(self) -> list[QImage]:
        """音符の絵を、重ねる順に返す。"""
        state, view = self._state, self._view
        ratio = self.devicePixelRatio()
        width, height = round(self.width() * ratio), round(self.height() * ratio)
        # 画像の行ごとに、鍵の行を求める。隣の鍵と区別できるよう、境目は空ける
        edges = (np.arange(height + 1) / ratio) / view.key_height + view.row
        rows = np.floor(edges[:-1]).astype(np.int64)
        if view.key_height * ratio >= 4:
            rows[np.floor(edges[1:]).astype(np.int64) != rows] = -1
        rows[rows >= KEYS] = -1
        layers, upper = NoteLayers(width), NoteLayers(width)
        # 淡い音符に隠れないよう、編集中のトラックを最後に重ねる
        editable, tracks = state.editable, enumerate(state.song["tracks"])
        for index, track in sorted(tracks, key=lambda item: item[1]["id"] in editable):
            name = track["id"]
            if name in editable or state.show_others:
                color = track_color(index)
                if name not in editable:
                    color.setAlphaF(0.3)
                elif not state.audible(name):
                    color.setAlphaF(0.55)
                else:
                    color.setAlphaF(_OPACITY)
                target = upper if self._thin(name) else layers
                self._layer(target, state.tables[name], color, name == state.track_id)
        images = [layers.image(rows, ratio)]
        if len(editable) == 2:
            thin = rows.copy()
            if view.key_height * ratio >= 6:
                place = (edges[:-1] + edges[1:]) / 2 % 1
                thin[(place < _DRUM_INSET) | (place > 1 - _DRUM_INSET)] = -1
            images.append(upper.image(thin, ratio))
        return images

    def _layer(self, layers: NoteLayers, table: NoteTable, color: QColor, active: bool) -> None:
        view, ratio = self._view, self.devicePixelRatio()
        numbers = table.within(view.tick, view.tick + view.ticks)

        def add(numbers: np.ndarray, color: QColor) -> None:
            starts = (table.starts[numbers] - view.tick) * view.scale * ratio
            ends = (table.ends[numbers] - view.tick) * view.scale * ratio
            layers.add(starts, ends, table.pitches[numbers], color)

        if not active or not self._state.selected:
            add(numbers, color)
            return
        plain = table.others(self._state.selected)[numbers]
        add(numbers[plain], color)
        # 動かしている音符は、元の位置に描かない
        if not (self._drag and self._drag.moved and self._drag.kind in ("move", "resize")):
            dark = text_color(self).lightness() > 127
            add(numbers[~plain], color.lighter(150) if dark else color.darker(150))

    def _draw_marks(self, painter: QPainter) -> None:
        """滑りを音符の左端の斜めの線、レガートを前の音符とつなぐ線で示す。"""
        state, view = self._state, self._view
        marks = state.marks
        if not marks:
            return
        moving = self._drag is not None and self._drag.moved and not self._drag.right
        # 反映される指定と、されない指定
        lines: tuple[list[QLineF], list[QLineF]] = ([], [])
        table = state.tables[state.editable[0]]
        numbers = table.within(view.tick, view.tick + view.ticks)
        if len(numbers) > _MAXIMUM_MARKS:
            return
        for number in numbers:
            note = table.notes[number]
            mark = marks.get(note["id"])
            if mark is None or (moving and note["id"] in state.selected):
                continue
            x, top = view.x(note["start"]), view.y(note["pitch"])
            middle, bottom = top + (view.key_height - 1) / 2, top + view.key_height - 1
            if note.get("glide"):
                width = min(note["glide"], note["length"]) * view.scale
                if width >= 2:
                    above = mark.source is not None and mark.source > note["pitch"]
                    ends = (top, bottom) if above else (bottom, top)
                    lines[bool(mark.glide_problem)].append(QLineF(x, ends[0], x + width, ends[1]))
            if note.get("legato"):
                start = middle
                if mark.previous and not mark.legato_problem:
                    start = view.y(mark.previous["pitch"]) + (view.key_height - 1) / 2
                group = lines[bool(mark.legato_problem)]
                group.append(QLineF(x, start, x, middle))
                # 同じ高さの音符どうしでも見えるよう、横の線を加える
                group.append(QLineF(x - 4, middle, x + 4, middle))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for group, color in zip(lines, (text_color(self), QColor(_IGNORED)), strict=True):
            painter.setPen(QPen(color, 1.8))
            painter.drawLines(group)
        painter.restore()

    def _draw_outlines(self, painter: QPainter) -> None:
        """読み直しで変わった音符と、選択した音符を枠で囲む。"""
        state, view = self._state, self._view
        painter.setBrush(Qt.BrushStyle.NoBrush)
        dragging = self._drag is not None and self._drag.moved and self._drag.kind != "scroll"
        areas: dict[str, list[QRectF]] = {"changed": [], "selected": []}
        for identifier, table in state.tables.items():
            active = identifier == state.track_id
            if identifier not in state.editable and not state.show_others:
                continue
            if not state.highlighted and not (active and state.selected):
                continue
            for number in table.within(view.tick, view.tick + view.ticks):
                note = table.notes[number]
                selected = active and note["id"] in state.selected
                if selected or note["id"] in state.highlighted:
                    thin = self._thin(identifier)
                    area = self._area(note["start"], note["length"], note["pitch"], thin)
                    areas["selected" if selected else "changed"].append(area)
        for name, color in (("changed", _CHANGED), ("selected", text_color(self))):
            if len(areas[name]) <= _MAXIMUM_OUTLINES and not (name == "selected" and dragging):
                painter.setPen(QPen(color, 2))
                painter.drawRects(areas[name])

    # ---- マウス ----

    def mousePressEvent(self, event: QMouseEvent) -> None:
        left = event.button() == Qt.MouseButton.LeftButton
        if not left and event.button() != Qt.MouseButton.RightButton:
            return
        if self._drag and event.buttons() != event.button():
            # もう一方のボタンでドラッグしている間は、始めない
            return
        state, position = self._state, event.position()
        state.clear_highlight()
        tick, pitch = self._view.tick_at(position.x()), self._view.pitch_at(position.y())
        control = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        kept = state.selected if shift or control else frozenset()
        if not left and control:
            row = self._view.row + position.y() / self._view.key_height
            self._drag = _Drag("scroll", position, tick, pitch, row=row)
            return
        if self._bar_mode.active:
            # 小節を選んでいる間は、音符を選ばせない
            if left:
                self._bar_mode.press(event)
            else:
                self._drag = _Drag("menu", position, tick, pitch)
            return
        if not left:
            self._drag = _Drag("band", position, tick, pitch, kept=kept)
            return
        track, note = self._note_at(position)
        if track is None or note is None:
            state.select(kept)
            self._drag = _Drag("create", position, tick, pitch)
            return
        # 選べるのは片方のトラックだけのため、もう一方の音符に触れたら、選択を移す
        state.activate(track)
        if shift:
            state.select(state.selected ^ {note["id"]})
            return
        if control:
            # 離すまでは、選択に加えるクリックか、複製のドラッグかを決めない
            selected = note["id"] in state.selected
            notes = state.selected_notes() if selected else [note]
            self._drag = _Drag("copy", position, tick, pitch, note, notes)
            return
        if note["id"] not in state.selected:
            state.select({note["id"]})
        kind = "resize" if self._on_edge(note, position) else "move"
        self._drag = _Drag(kind, position, tick, pitch, note, state.selected_notes())

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        self._pointer = position
        self._report_pointer()
        drag = self._drag
        if drag is None and self._bar_mode.move(self, event):
            return
        if drag is None:
            _, note = self._note_at(position)
            on_edge = note is not None and self._on_edge(note, position)
            shape = Qt.CursorShape.SizeHorCursor if on_edge else Qt.CursorShape.ArrowCursor
            self.setCursor(shape)
            return
        if not drag.moved:
            if (position - drag.origin).manhattanLength() < _DRAG_DISTANCE:
                return
            if drag.kind == "create" and not self._start_creating(drag):
                return
            drag.moved = True
            if drag.kind == "band":
                self._state.select(drag.kept)
            elif drag.kind == "copy":
                self._state.select(note["id"] for note in drag.notes)
            self.refresh()
        if drag.kind == "menu":
            return
        if drag.kind == "scroll":
            # つかんだ場所が、マウスに付いてくるように動かす
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            view = self._view
            view.move(drag.tick - position.x() / view.scale, drag.row - position.y() / view.key_height)
        elif drag.kind == "band":
            drag.corner = position
            self.update()
        else:
            self._scroll_outside(position)
            if drag.kind == "create":
                self._stretch(drag, position, self._unit(event))
            else:
                free = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
                self._move(drag, position, free)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag is None:
            self._bar_mode.release(event)
            return
        if event.button() != (Qt.MouseButton.RightButton if self._drag.right else Qt.MouseButton.LeftButton):
            return
        drag, self._drag = self._drag, None
        self.refresh()
        if drag.kind == "scroll":
            self.unsetCursor()
        if not drag.moved:
            if drag.right:
                self._menu(drag).popup(event.globalPosition().toPoint())
                return
            if drag.grabbed and drag.kind == "copy":
                self._state.select(self._state.selected ^ {drag.grabbed["id"]})
            elif drag.grabbed:
                # 選択した音符の1つを押しただけなら、それだけを選ぶ
                self._state.select({drag.grabbed["id"]})
            return
        if drag.kind == "band":
            self._select_band(drag, event.position())
        elif drag.kind != "menu" and (drag.kind == "create" or drag.ticks or drag.semitones):
            self._finish(drag)

    def _menu(self, drag: _Drag) -> QMenu:
        """右クリックのメニューを作る。音符の上ではその音符を選び、空いた場所では貼り付けだけにする。"""
        if self._bar_mode.active:
            return self._bar_mode.menu(self, drag.origin.x())
        state, actions = self._state, self._actions
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        track, note = self._note_at(drag.origin)
        if track is None or note is None:
            paste = menu.addAction("貼り付け", lambda: actions.paste_at(drag.tick, drag.pitch))
            paste.setEnabled(actions.can_paste)
            return menu
        state.activate(track)
        # 複数を選んでいて、その 1 つを押した場合は、まとめて操作できるようにする
        if note["id"] not in state.selected:
            state.select({note["id"]})
        menu.addAction("コピー", actions.copy)
        menu.addAction("複製", actions.duplicate)
        menu.addSeparator()
        menu.addAction("切り取り", actions.cut)
        return menu

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """同時編集で、音色の音符の上に、ドラムの音符を重ねて置く。

        ドラッグでは下の音符が動くため、この場合だけダブルクリックを使う。
        """
        if self._bar_mode.active:
            self.mousePressEvent(event)
            return
        state, position = self._state, event.position()
        pitch = self._view.pitch_at(position.y())
        track, below = state.input_track(pitch), self._note_at(position)[0]
        left = event.button() == Qt.MouseButton.LeftButton
        control = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if not left or control or track is None or below is None or below == track:
            # 続けて置くときや選ぶときの、すばやい 2 回目の操作を逃さない
            self.mousePressEvent(event)
            return
        self._drag = None
        unit = self._unit(event)
        # 押した場所を含むマスに置く
        start = int(self._view.tick_at(position.x()) // unit * unit)
        state.activate(track)
        note = Placement(start, self._actions.length, pitch, self._actions.velocity)
        if self._actions.add([note]):
            state.sounded.emit(pitch)

    def cancel(self) -> bool:
        """ドラッグを取りやめ、元に戻す。"""
        drag, self._drag = self._drag, None
        if drag and drag.kind == "scroll":
            self.unsetCursor()
        self.refresh()
        return drag is not None

    def leaveEvent(self, event: QEvent) -> None:
        self._pointer = None
        self.left.emit()
        super().leaveEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        self._view.resize(self.width(), self.height())
        super().resizeEvent(event)

    def _report_pointer(self) -> None:
        if self._pointer is not None:
            x, y = self._pointer.x(), self._pointer.y()
            self.hovered.emit(self._view.tick_at(x), self._view.pitch_at(y))

    def _unit(self, event: QMouseEvent) -> int:
        """音符を置くマスの幅を返す。"""
        free = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        return 1 if free or not self._state.snap else self._state.snap

    def _start_creating(self, drag: _Drag) -> bool:
        """押した高さの入力先を操作の対象にする。なければ、ドラッグをやめて理由を示す。"""
        track = self._state.input_track(drag.pitch)
        if track is None:
            self._drag = None
            self._state.refused.emit(NO_TRACK)
            return False
        self._state.activate(track)
        return True

    def _note_at(self, position: QPointF) -> tuple[str | None, Note | None]:
        """編集できる音符と、そのトラックを返す。重なっていれば、上のドラムを優先する。"""
        tick, pitch = self._view.tick_at(position.x()), self._view.pitch_at(position.y())
        for name in reversed(self._state.editable):
            note = self._state.tables[name].at(tick, pitch)
            if note:
                return name, note
        return None, None

    def _on_edge(self, note: Note, position: QPointF) -> bool:
        right = self._view.x(note["start"] + note["length"])
        return right - position.x() <= min(_EDGE, note["length"] * self._view.scale / 3)

    def _scroll_outside(self, position: QPointF) -> None:
        """画面の外へ動かしている間は、表示も動かす。"""
        if not 0 <= position.x() <= self.width():
            direction = 1 if position.x() > 0 else -1
            self._view.move(tick=self._view.tick + direction * self._view.ticks * 0.03)

    def _stretch(self, drag: _Drag, position: QPointF, unit: int) -> None:
        """押した場所から今の場所までのマスを覆う音符にする。左へも延ばせる。"""
        state = self._state
        assert state.track
        low, high = sorted((drag.tick, max(0.0, self._view.tick_at(position.x()))))
        start = int(low // unit * unit)
        end = max(math.ceil(high / unit) * unit, start + unit)
        drag.placements = [Placement(start, end - start, drag.pitch, self._actions.velocity)]
        table = state.tables[state.track["id"]]
        drag.valid = can_place(state.track, table, (), drag.placements)
        self.update()

    def _move(self, drag: _Drag, position: QPointF, free: bool) -> None:
        state, grabbed = self._state, drag.grabbed
        assert grabbed and state.track
        change = self._view.tick_at(position.x()) - drag.tick
        semitones = 0
        if drag.kind == "resize":
            right = grabbed["start"] + grabbed["length"]
            ticks = state.placed(right + change, free) - right
            # 長さが 0 以下になる音符を作らない
            ticks = max(ticks, 1 - min(note["length"] for note in drag.notes))
            drag.placements = [placed(note, longer=ticks) for note in drag.notes]
        else:
            ticks = state.placed(grabbed["start"] + change, free) - grabbed["start"]
            semitones = self._view.pitch_at(position.y()) - drag.pitch
            drag.placements = [placed(note, ticks, semitones) for note in drag.notes]
        if semitones != drag.semitones:
            state.sounded.emit(grabbed["pitch"] + semitones)
        drag.ticks, drag.semitones = ticks, semitones
        ignored = () if drag.kind == "copy" else state.selected
        table = state.tables[state.track["id"]]
        drag.valid = can_place(state.track, table, ignored, drag.placements)
        self.update()

    def _finish(self, drag: _Drag) -> None:
        """置けない場合は、操作の検証が理由を示し、曲は変わらない。"""
        if drag.kind == "create":
            if self._actions.add(drag.placements):
                self._state.sounded.emit(drag.pitch)
        elif drag.kind == "copy":
            self._actions.add(drag.placements)
        elif drag.kind == "move":
            self._actions.move(drag.ticks, drag.semitones)
        else:
            values = [
                {"id": note["id"], "length": note["length"] + drag.ticks} for note in drag.notes
            ]
            self._actions.update(values)

    def _select_band(self, drag: _Drag, corner: QPointF) -> None:
        """範囲の音符を選ぶ。同時編集ではドラムを優先し、選択に加える場合は同じトラックから選ぶ。"""
        state = self._state
        area = QRectF(drag.origin, corner).normalized()
        names = (state.track_id,) if drag.kept else reversed(state.editable)
        for name in names:
            inside = self._inside(state.tables[name], area)
            if inside:
                state.activate(name)
                state.select(drag.kept | inside)
                return

    def _inside(self, table: NoteTable, area: QRectF) -> frozenset[str]:
        view = self._view
        numbers = table.within(view.tick_at(area.left()), view.tick_at(area.right()))
        low, high = view.pitch_at(area.bottom()), view.pitch_at(area.top())
        pitches = table.pitches[numbers]
        inside = numbers[(pitches >= low) & (pitches <= high)]
        return frozenset(table.notes[number]["id"] for number in inside)
