"""小節を選んでいる間の、範囲の表示とマウス操作。目盛り、ピアノロール、変化の欄で共通に使う。"""

from dataclasses import dataclass

from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QMenu, QWidget

from retro_music_master.gui.bar_actions import BarActions
from retro_music_master.gui.state import State, Viewport

# 範囲の端に付けるスライダーの幅と、その外側でもつかめる幅、ドラッグとみなす距離（画素）
_HANDLE_WIDTH = 8
_HANDLE_MARGIN = 4
_DRAG_DISTANCE = 4
# 繰り返す範囲（強調色）と見分けられる色
_COLOR = "#2fa36b"
_INVALID = "#e5484d"


@dataclass
class _Drag:
    """ドラッグの途中の状態。kind は move、copy、left、right、extend のいずれかとする。"""

    kind: str
    x: float
    # 押した小節と、始める前の範囲
    bar: int
    before: tuple[int, int]
    # 移動、複製の先頭の小節
    target: int
    valid: bool = True
    moved: bool = False
    button: Qt.MouseButton = Qt.MouseButton.LeftButton


class BarMode(QObject):
    """小節の選択範囲を、どの部品の上からでも同じように操作する。"""

    # ドラッグの途中の表示が変わったことを知らせる
    changed = Signal()

    def __init__(self, state: State, view: Viewport, actions: BarActions) -> None:
        super().__init__()
        self._state, self._view, self._actions = state, view, actions
        self._drag: _Drag | None = None

    @property
    def active(self) -> bool:
        return self._state.bars is not None

    def bar_at(self, x: float) -> int:
        return self._state.meters.locate(max(0, int(self._view.tick_at(x))))[0]

    def select(self, bar: int) -> None:
        self._state.set_bars((bar, bar))

    def begin(self, bar: int, x: float, button: Qt.MouseButton) -> None:
        """長押しで選ぶ。button を押したまま動かすと、範囲を広げられるようにする。"""
        self.select(bar)
        self._drag = _Drag("extend", x, bar, (bar, bar), bar, button=button)

    # ---- 描画 ----

    def draw(self, painter: QPainter, width: int, height: int) -> None:
        bars = self._state.bars
        if bars is None:
            return
        left, right = self._sides(bars)
        painter.save()
        painter.fillRect(QRectF(left, 0, right - left, height), _tinted(_COLOR, 0.2))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(_COLOR))
        size = min(_HANDLE_WIDTH, (right - left) / 3)
        # 音符を隠さないよう、縦いっぱいには線だけを引き、つまみは中央に置く
        grip = min(height - 4, 36)
        for x, start in ((left, left), (right, right - size)):
            painter.drawRect(QRectF(x - 1, 0, 2, height))
            painter.drawRoundedRect(QRectF(start, (height - grip) / 2, size, grip), 2, 2)
        drag = self._drag
        if drag and drag.moved and drag.kind in ("move", "copy") and drag.target != bars[0]:
            left, right = self._sides((drag.target, drag.target + bars[1] - bars[0]))
            color = _COLOR if drag.valid else _INVALID
            painter.setBrush(_tinted(color, 0.25))
            painter.setPen(QPen(QColor(color), 2, Qt.PenStyle.DashLine))
            painter.drawRect(QRectF(left, 1, right - left, height - 2))
        painter.restore()

    def _sides(self, bars: tuple[int, int]) -> tuple[float, float]:
        start, end = self._state.bar_range(*bars)
        return self._view.x(start), self._view.x(end)

    # ---- マウス ----

    def press(self, event: QMouseEvent) -> bool:
        """左ボタンの操作を受け取り、部品の本来の操作を止めるかを返す。"""
        bars = self._state.bars
        if bars is None:
            return False
        if event.button() != Qt.MouseButton.LeftButton:
            return True
        x = event.position().x()
        bar, edge = self.bar_at(x), self._edge_at(x)
        if edge:
            self._drag = _Drag(edge, x, bar, bars, bars[0])
        elif bars[0] <= bar <= bars[1]:
            control = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            self._drag = _Drag("copy" if control else "move", x, bar, bars, bars[0])
        else:
            self._drag = None
            self._state.set_bars(None)
        return True

    def move(self, widget: QWidget, event: QMouseEvent) -> bool:
        x, drag = event.position().x(), self._drag
        if not self.active:
            return False
        if drag is None:
            bars = self._state.bars
            inside = bars is not None and bars[0] <= self.bar_at(x) <= bars[1]
            shape = Qt.CursorShape.ArrowCursor
            if self._edge_at(x):
                shape = Qt.CursorShape.SizeHorCursor
            elif inside:
                shape = Qt.CursorShape.OpenHandCursor
            widget.setCursor(shape)
            return True
        if not drag.moved and abs(x - drag.x) < _DRAG_DISTANCE:
            return True
        drag.moved = True
        if not 0 <= x <= widget.width():
            # 画面の外へ動かしている間は、表示も動かす
            step = self._view.ticks * (0.03 if x > 0 else -0.03)
            self._view.move(tick=self._view.tick + step)
        self._follow(drag, x)
        self.changed.emit()
        return True

    def _follow(self, drag: _Drag, x: float) -> None:
        first, last = drag.before
        if drag.kind == "extend":
            bar = self.bar_at(x)
            self._state.set_bars((min(bar, drag.bar), max(bar, drag.bar)))
        elif drag.kind == "left":
            self._state.set_bars((min(self._line_at(x), last), last))
        elif drag.kind == "right":
            self._state.set_bars((first, max(self._line_at(x) - 1, first)))
        else:
            drag.target = max(1, first + self.bar_at(x) - drag.bar)
            drag.valid = self._actions.fits(drag.target)

    def release(self, event: QMouseEvent) -> bool:
        drag = self._drag
        if drag is None or event.button() != drag.button:
            return self.active
        self._drag = None
        if drag.moved and drag.kind == "move":
            self._actions.move(drag.target)
        elif drag.moved and drag.kind == "copy":
            self._actions.copy_to(drag.target)
        self.changed.emit()
        return True

    def cancel(self) -> bool:
        """ドラッグを取りやめ、始める前の範囲に戻す。"""
        drag, self._drag = self._drag, None
        if drag is None:
            return False
        if self.active:
            self._state.set_bars(drag.before)
        self.changed.emit()
        return True

    def menu(self, widget: QWidget, x: float) -> QMenu:
        """右クリックのメニューを作る。範囲の外では、押した小節から貼り付ける。"""
        actions, bars, bar = self._actions, self._state.bars, self.bar_at(x)
        menu = QMenu(widget)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if bars and bars[0] <= bar <= bars[1]:
            menu.addAction("コピー", actions.copy)
            menu.addAction("複製", actions.duplicate)
            menu.addAction("切り取り", actions.cut)
        else:
            paste = menu.addAction("貼り付け", lambda: actions.paste(bar))
            paste.setEnabled(actions.can_paste)
        return menu

    def _edge_at(self, x: float) -> str:
        """スライダーの上なら、left か right を返す。"""
        if self._state.bars is None:
            return ""
        left, right = self._sides(self._state.bars)
        size = min(_HANDLE_WIDTH, (right - left) / 3)
        if left - _HANDLE_MARGIN <= x <= left + size:
            return "left"
        return "right" if right - size <= x <= right + _HANDLE_MARGIN else ""

    def _line_at(self, x: float) -> int:
        """最も近い小節線から始まる小節を返す。"""
        bar = self.bar_at(x)
        left, right = self._sides((bar, bar))
        return bar if x - left < right - x else bar + 1


def _tinted(name: str, strength: float) -> QColor:
    color = QColor(name)
    color.setAlphaF(strength)
    return color
