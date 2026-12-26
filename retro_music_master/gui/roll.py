"""ピアノロールの画面の組み立てと、鍵盤、全体図。"""

import math

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QImage,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QScrollBar,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from retro_music_master.gui.bar_actions import BarActions
from retro_music_master.gui.bar_mode import BarMode
from retro_music_master.gui.change_view import ChangeView
from retro_music_master.gui.lanes import LANES, VELOCITY, offered, usable
from retro_music_master.gui.linked import draw_playhead
from retro_music_master.gui.note_actions import NoteActions
from retro_music_master.gui.note_view import NoteView
from retro_music_master.gui.painting import (
    BLACK_KEYS,
    NoteLayers,
    accent_color,
    base_color,
    begin,
    drum_color,
    shade_color,
    text_color,
    track_color,
)
from retro_music_master.gui.ruler import Corner, Ruler
from retro_music_master.gui.state import State, Viewport
from retro_music_master.gui.tips import KINDS, TEMPO, TEMPO_DOWN, TEMPO_UP, describe
from retro_music_master.song.pitch import HIGHEST_NOTE, LOWEST_NOTE, note_name

_KEY_WIDTH = 92
# 黒鍵の長さ（鍵盤の幅に対する割合）
_BLACK_LENGTH = 0.62
# 鍵の縁の幅（画素）。鍵が低くて面が見えなくなる場合は 1 にする
_BEVEL = 2
_LOWEST_BEVELED = 8
# 鍵の面、左上からの光が当たる縁、影になる縁の色
_WHITE = ("#fffbf0", "#ffffff", "#d0d0d0")
_BLACK = ("#404040", "#7f7f7f", "#101010")
_OVERVIEW_HEIGHT = 58
_WHEEL_STEP = 120


class PianoKeys(QWidget):
    """左端の鍵盤。押している間だけ音を鳴らす。"""

    pressed = Signal(int)
    released = Signal()

    def __init__(self, state: State, view: Viewport) -> None:
        super().__init__()
        self._state, self._view = state, view
        self._pitch: int | None = None
        # マウスを重ねた、音符を置く欄の高さ
        self._hovered: int | None = None
        self.setFixedWidth(_KEY_WIDTH)
        for signal in (view.changed, state.track_changed, state.song_changed):
            signal.connect(self.update)

    def hover(self, pitch: int | None) -> None:
        """音符を置く欄でマウスを重ねている高さの鍵に、音名を示す。None なら消す。"""
        if pitch != self._hovered:
            self._hovered = pitch
            self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = begin(self)
        height = self._view.key_height
        track = self._state.track
        drum = track is not None and track["type"] == "drum"
        assigned = {key["key"]: key["tone"] for key in track["keys"]} if track and drum else {}
        font = painter.font()
        font.setPixelSize(min(12, max(8, round(height * 0.8))))
        painter.setFont(font)
        first, last = self._view.pitch_at(self.height()), self._view.pitch_at(0)
        if not drum or self._state.drum_rows:
            self._draw_piano(painter, first, last)
            if self._state.drum_rows:
                self._draw_drum_rows(painter)
            return
        for pitch in range(first, last + 1):
            area = QRectF(0, self._view.y(pitch), self.width(), height)
            if pitch == self._pitch:
                painter.fillRect(area, accent_color(self))
            else:
                used = pitch in assigned
                painter.fillRect(
                    area, text_color(self, 0.06) if used else shade_color(self, 0.28)
                )
            painter.setPen(text_color(self, 0.15))
            painter.drawLine(area.bottomLeft(), area.bottomRight())
            if pitch in assigned and height >= 8:
                painter.setPen(text_color(self))
                label = f"{note_name(pitch)} {self._state.tone_names[assigned[pitch]]}"
                self._label(painter, area, label, Qt.AlignmentFlag.AlignLeft)

    def _draw_piano(self, painter: QPainter, first: int, last: int) -> None:
        # 白鍵は隣の黒鍵の下まで広がるため、1つ外の鍵から描き、黒鍵を上に重ねる
        pitches = range(max(first - 1, LOWEST_NOTE), min(last + 1, HIGHEST_NOTE) + 1)
        for pitch in sorted(pitches, key=lambda pitch: pitch % 12 in BLACK_KEYS):
            area = self._key_area(pitch)
            pressed = pitch == self._pitch
            black = pitch % 12 in BLACK_KEYS
            self._draw_key(painter, area, _BLACK if black else _WHITE, pressed)
            named = pitch % 12 == 0 and pitch not in self._state.drum_rows
            if named and self._view.key_height >= 5:
                painter.setPen(QColor("#333333"))
                # 押した鍵の文字は、面と一緒に沈んで見えるようにずらす
                moved = area.translated(1, 1) if pressed else area
                self._label(painter, moved, note_name(pitch), Qt.AlignmentFlag.AlignRight)
        if self._hovered is not None and self._hovered not in self._state.drum_rows:
            self._draw_hovered(painter, self._hovered)

    def _draw_hovered(self, painter: QPainter, pitch: int) -> None:
        """鍵の上に音名を描く。鍵が低くても読めるよう、文字の高さまで鍵の色を敷く。"""
        black = pitch % 12 in BLACK_KEYS
        painter.save()
        font = painter.font()
        font.setPixelSize(max(11, font.pixelSize()))
        painter.setFont(font)
        # 白鍵の文字は黒鍵の右側に置き、いつも示している C の音名と揃える
        area = self._key_area(pitch)
        left = 0 if black else area.width() * _BLACK_LENGTH
        middle = self._view.y(pitch) + self._view.key_height / 2
        half = max(self._view.key_height, painter.fontMetrics().height()) / 2
        plate = QRectF(left, middle - half, area.right() - left, half * 2)
        # 端の行でも、文字が欠けないようにする
        plate.moveTop(min(max(plate.top(), 0), self.height() - plate.height()))
        face = QColor((_BLACK if black else _WHITE)[0])
        painter.fillRect(plate, _mixed(face, accent_color(self), 0.35))
        painter.setPen(QColor("#ffffff" if black else "#333333"))
        self._label(painter, plate, key_label(pitch), Qt.AlignmentFlag.AlignRight)
        painter.restore()

    def _draw_drum_rows(self, painter: QPainter) -> None:
        """同時編集で、ドラムへの入力とする行に、鍵盤の代わりに音色名を示す。"""
        height = self._view.key_height
        rows = self._state.drum_rows
        color = drum_color(self._state)
        for pitch, tone in rows.items():
            area = QRectF(0, self._view.y(pitch), self.width(), height)
            if area.bottom() < 0 or area.top() > self.height():
                continue
            pressed = pitch == self._pitch
            face = accent_color(self) if pressed else _mixed(base_color(self), color, 0.35)
            painter.fillRect(area, face)
            painter.setPen(text_color(self, 0.3))
            painter.drawLine(area.bottomLeft(), area.bottomRight())
            if height >= 8:
                painter.setPen(text_color(self))
                label = f"{note_name(pitch)} {self._state.tone_names[tone]}"
                self._label(painter, area, label, Qt.AlignmentFlag.AlignLeft)

    def _key_area(self, pitch: int) -> QRectF:
        """鍵の範囲を返す。白鍵は、黒鍵のある行の中央まで広げる。"""
        height = self._view.key_height
        top = self._view.y(pitch)
        bottom = top + height
        width = float(self.width())
        if pitch % 12 in BLACK_KEYS:
            width *= _BLACK_LENGTH
        else:
            top -= height / 2 if (pitch + 1) % 12 in BLACK_KEYS else 0
            bottom += height / 2 if (pitch - 1) % 12 in BLACK_KEYS else 0
        # 縁の太さが鍵ごとに変わらないよう、画面の画素に揃える
        ratio = self.devicePixelRatioF()
        left, top, right, bottom = (round(v * ratio) / ratio for v in (0, top, width, bottom))
        return QRectF(left, top, right - left, bottom - top)

    def _draw_key(
        self, painter: QPainter, area: QRectF, colors: tuple[str, str, str], pressed: bool
    ) -> None:
        """面と縁を描く。押した鍵は、明暗を逆にして沈んで見せ、面に強調色を混ぜる。"""
        face, light, dark = map(QColor, colors)
        if pressed:
            light, dark = dark, light
            face = _mixed(face, accent_color(self), 0.45)
        ratio = self.devicePixelRatioF()
        bevel = _BEVEL if self._view.key_height >= _LOWEST_BEVELED else 1
        bevel = math.ceil(bevel * ratio) / ratio
        inner = area.adjusted(bevel, bevel, -bevel, -bevel)
        painter.fillRect(area, light)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dark)
        corners = (
            area.topRight(), area.bottomRight(), area.bottomLeft(),
            inner.bottomLeft(), inner.bottomRight(), inner.topRight(),
        )  # fmt: skip
        painter.drawPolygon(QPolygonF(corners))
        painter.fillRect(inner, face)

    def _key_at(self, position: QPointF) -> int:
        """見えている鍵の高さを返す。黒鍵の右側では、広がっている白鍵とする。"""
        pitch = self._view.pitch_at(position.y())
        track, rows = self._state.track, self._state.drum_rows
        drum = pitch in rows if rows else track is not None and track["type"] == "drum"
        if drum or pitch % 12 not in BLACK_KEYS or position.x() < self.width() * _BLACK_LENGTH:
            return pitch
        middle = self._view.y(pitch) + self._view.key_height / 2
        return pitch + 1 if position.y() < middle else pitch - 1

    def _label(
        self, painter: QPainter, area: QRectF, text: str, side: Qt.AlignmentFlag
    ) -> None:
        # 行より文字が高い場合も読めるよう、上下に広げる
        area = area.adjusted(6, -4, -2, 4)
        # 幅に収まらない音色名は、途中を省いて示す
        text = painter.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideRight, int(area.width())
        )
        painter.drawText(area, side | Qt.AlignmentFlag.AlignVCenter, text)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press(self._key_at(event.position()))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._pitch is not None:
            pitch = self._key_at(event.position())
            if pitch != self._pitch:
                self._press(pitch)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._pitch is not None:
            self._pitch = None
            self.released.emit()
            self.update()

    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = event.angleDelta().y() / _WHEEL_STEP
        modifiers = event.modifiers()
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            # Shift も押している場合は、ピアノロールと同じ範囲で変える
            standard = not modifiers & Qt.KeyboardModifier.ShiftModifier
            self._view.zoom_keys(1.15**steps, event.position().y(), standard)
        else:
            self._view.move(row=self._view.row - steps * 4)
        event.accept()

    def _press(self, pitch: int) -> None:
        self._pitch = pitch
        self.pressed.emit(pitch)
        self.update()


def key_label(pitch: int) -> str:
    """鍵盤に示す音名を返す。C と D の間の黒鍵は ♭、ほかの黒鍵は # とし、オクターブの後に付ける。"""
    if pitch % 12 == 1:
        return f"{note_name(pitch + 1)}♭"
    name = note_name(pitch)
    return f"{name[0]}{name[2:]}#" if "#" in name else name


def _mixed(first: QColor, second: QColor, amount: float) -> QColor:
    """2つの色を混ぜる。amount は second の割合とする。"""
    pairs = zip(first.getRgb()[:3], second.getRgb()[:3], strict=True)
    return QColor(*(round(a + (b - a) * amount) for a, b in pairs))


class Overview(QWidget):
    """曲全体の音符の分布。クリックとドラッグで、ピアノロールの位置を動かす。"""

    def __init__(self, state: State, view: Viewport) -> None:
        super().__init__()
        self._state, self._view = state, view
        self._picture: QImage | None = None
        self._picture_size = (0, 0, 0.0)
        self.setFixedHeight(_OVERVIEW_HEIGHT)
        self.setToolTip("クリックまたはドラッグで、表示する位置を移動します")
        for signal in (state.song_changed, state.track_changed):
            signal.connect(self._refresh)
        for signal in (view.changed, state.tick_changed, state.span_changed):
            signal.connect(self.update)

    def sizeHint(self) -> QSize:
        return QSize(800, _OVERVIEW_HEIGHT)

    def _refresh(self) -> None:
        self._picture = None
        self.update()

    def _x(self, tick: float) -> float:
        return tick / self._state.end * self.width()

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = begin(self)
        size = (self.width(), self.height(), self.devicePixelRatio())
        if self._picture is None or self._picture_size != size:
            self._picture, self._picture_size = self._draw_notes(), size
        loop = self._state.song["loop_start"]
        if loop is not None:
            left = self._x(loop)
            area = QRectF(left, 0, self.width() - left, self.height())
            painter.fillRect(area, accent_color(self, 0.1))
        if self._state.span:
            left, right = (self._x(tick) for tick in self._state.span)
            painter.fillRect(QRectF(left, 0, right - left, self.height()), accent_color(self, 0.3))
        painter.drawImage(0, 0, self._picture)
        self._draw_numbers(painter)
        left = self._x(self._view.tick)
        width = min(self._view.ticks / self._state.end * self.width(), self.width() - left)
        painter.setPen(QPen(text_color(self, 0.8), 1.5))
        painter.drawRect(QRectF(left, 1, width, self.height() - 2).adjusted(1, 0, -1, 0))
        draw_playhead(self, painter, self._x(self._state.tick))

    def _draw_numbers(self, painter: QPainter) -> None:
        meters = self._state.meters
        bars = meters.locate(self._state.end)[0]
        step = 1
        while self.width() / bars * step < 36:
            step *= 2
        font = painter.font()
        font.setPixelSize(10)
        painter.setFont(font)
        painter.setPen(text_color(self, 0.7))
        for bar in range(1, bars + 1, step):
            tick = meters.bar_start(bar)
            if tick < self._state.end:
                painter.drawText(QPointF(self._x(tick) + 3, 11), str(bar))

    def _draw_notes(self) -> QImage:
        ratio = self.devicePixelRatio()
        width, height = round(self.width() * ratio), round(self.height() * ratio)
        layers = NoteLayers(width)
        # 番号の下に、使っている音域だけを収める
        used = [table.pitches for table in self._state.tables.values() if len(table.pitches)]
        low = min((int(item.min()) for item in used), default=LOWEST_NOTE)
        high = max((int(item.max()) for item in used), default=HIGHEST_NOTE)
        low, high = max(LOWEST_NOTE, low - 2), min(HIGHEST_NOTE, high + 2)
        top = round(13 * ratio)
        rows = np.full(height, -1, np.int64)
        count = high - low + 1
        rows[top:] = HIGHEST_NOTE - high + np.arange(height - top) * count // max(1, height - top)
        scale = width / self._state.end
        tracks = [track["id"] for track in self._state.song["tracks"]]
        editable = self._state.editable
        order = sorted(range(len(tracks)), key=lambda n: tracks[n] in editable)
        for index in order:
            table = self._state.tables[tracks[index]]
            color = track_color(index)
            if tracks[index] not in editable:
                color.setAlphaF(0.4)
            layers.add(table.starts * scale, table.ends * scale, table.pitches, color)
        return layers.image(rows, ratio)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._center(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._center(event)

    def _center(self, event: QMouseEvent) -> None:
        tick = event.position().x() / self.width() * self._state.end
        self._view.move(tick=tick - self._view.ticks / 2)


class RollPanel(QWidget):
    """全体図、目盛り、鍵盤、ピアノロール、変化の欄を並べる。"""

    def __init__(self, state: State) -> None:
        super().__init__()
        self._state = state
        self.view = Viewport(state)
        self.overview = Overview(state, self.view)
        self.bars = BarActions(state)
        self.bar_mode = BarMode(state, self.view, self.bars)
        self.ruler = Ruler(state, self.view, self.bar_mode)
        self.corner = Corner(state)
        self.corner.clicked.connect(lambda: self.ruler.seek_requested.emit(0.0))
        self.keys = PianoKeys(state, self.view)
        self.actions = NoteActions(state)
        self.notes = NoteView(state, self.view, self.actions, self.bar_mode)
        self.notes.hovered.connect(lambda _tick, pitch: self.keys.hover(pitch))
        self.notes.left.connect(lambda: self.keys.hover(None))
        self.changes = ChangeView(state, self.view, self.actions, self.bar_mode)
        # 曲が変わると、ドラッグの元にした音符や点がなくなる場合がある
        state.song_changed.connect(lambda: self.cancel())
        self.kinds = QComboBox()
        self.kinds.setFixedWidth(_KEY_WIDTH)
        # 鍵盤の幅に「フィードバック」と印が収まるよう、文字を小さくする
        font = self.kinds.font()
        font.setPixelSize(10)
        self.kinds.setFont(font)
        # 欄より長い名前も、一覧では全部見えるようにする
        self.kinds.view().setMinimumWidth(_KEY_WIDTH + 60)
        self.kinds.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.kinds.currentIndexChanged.connect(
            lambda: self.changes.set_kind(self.kinds.currentData())
        )
        state.track_changed.connect(self._update_kinds)
        state.song_changed.connect(self._update_kinds)
        self._update_kinds()

        self._horizontal = QScrollBar(Qt.Orientation.Horizontal)
        self._vertical = QScrollBar(Qt.Orientation.Vertical)
        self._horizontal.valueChanged.connect(lambda value: self._scroll(tick=float(value)))
        self._vertical.valueChanged.connect(lambda value: self._scroll(row=value / 100))
        self.view.changed.connect(self._update_scroll_bars)

        upper = QWidget()
        grid = _grid(upper)
        grid.addWidget(self.corner, 0, 0)
        grid.addWidget(self.ruler, 0, 1)
        grid.addWidget(self.keys, 1, 0)
        grid.addWidget(self.notes, 1, 1)
        grid.addWidget(self._vertical, 1, 2)
        grid.setRowStretch(1, 1)
        lower = QWidget()
        grid = _grid(lower)
        grid.addWidget(self.kinds, 0, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.changes, 0, 1)
        # 上の段と右端を揃える
        space = QWidget()
        space.setFixedWidth(self._vertical.sizeHint().width())
        grid.addWidget(space, 0, 2)
        grid.addWidget(self._horizontal, 1, 1)
        grid.setRowStretch(0, 1)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.addWidget(upper)
        self.splitter.addWidget(lower)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setCollapsible(0, False)
        self.splitter.setSizes([600, 120])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.overview)
        layout.addWidget(self.splitter, 1)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        tempo = self.corner.tempo
        special = (
            (self.kinds, KINDS), (tempo.value, TEMPO),
            (tempo.minus, TEMPO_DOWN), (tempo.plus, TEMPO_UP),
        )  # fmt: skip
        describe(self, special=special)

    def covers(self, place: QPoint) -> bool:
        """画面上の位置が、全体図を除くタイムラインの上にあるかを返す。"""
        area = self.splitter
        return area.isVisible() and area.rect().contains(area.mapFromGlobal(place))

    def pointed(self, place: QPoint) -> tuple[float, int | None] | None:
        """画面上の位置に当たる tick と、ピアノロールの上なら音の高さを返す。"""
        for part in (self.notes, self.ruler, self.changes):
            spot = part.mapFromGlobal(place)
            if part.isVisible() and part.rect().contains(spot):
                pitch = self.view.pitch_at(spot.y()) if part is self.notes else None
                return max(0.0, self.view.tick_at(spot.x())), pitch
        return None

    def cancel(self) -> bool:
        """途中のドラッグを取りやめる。"""
        return any([part.cancel() for part in (self.notes, self.changes, self.ruler, self.bar_mode)])

    def _scroll(self, tick: float | None = None, row: float | None = None) -> None:
        self.view.move(tick, row)

    def _update_scroll_bars(self) -> None:
        for bar, value, maximum, page, unit in (
            (self._horizontal, self.view.tick, self.view.maximum_tick, self.view.ticks, 1),
            (self._vertical, self.view.row, self.view.maximum_row, self.view.rows, 100),
        ):
            bar.blockSignals(True)
            bar.setRange(0, math.ceil(maximum * unit))
            bar.setPageStep(max(1, round(page * unit)))
            bar.setSingleStep(max(1, round(page * unit / 10)))
            bar.setValue(round(value * unit))
            bar.blockSignals(False)

    def _update_kinds(self) -> None:
        """トラックの音色で使える曲線だけを、選択肢に出す。"""
        track, tone = self._state.track, self._state.tone
        names = offered(track, tone)
        items = [
            (LANES[name].label if name == VELOCITY or (track and usable(track, tone, name))
             else f"⚠ {LANES[name].label}", name)
            for name in names
        ]  # fmt: skip
        count = self.kinds.count()
        if items == [(self.kinds.itemText(n), self.kinds.itemData(n)) for n in range(count)]:
            return
        current = self.changes.kind
        self.kinds.blockSignals(True)
        self.kinds.clear()
        for label, name in items:
            self.kinds.addItem(label, name)
        self.kinds.setCurrentIndex(max(0, self.kinds.findData(current)))
        self.kinds.blockSignals(False)
        if self.kinds.currentData() != current:
            self.changes.set_kind(self.kinds.currentData())


def _grid(parent: QWidget) -> QGridLayout:
    grid = QGridLayout(parent)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setSpacing(0)
    grid.setColumnStretch(1, 1)
    grid.setColumnMinimumWidth(0, _KEY_WIDTH)
    return grid
