"""AI の作業中に、画面を暗くして操作を止める。動作は documents/06-GUI.md に示す。"""

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from retro_music_master.gui.export import ExportDialog
from retro_music_master.gui.tips import LOCK, describe
from retro_music_master.work import TIMEOUT, Work

# AI の操作がこの時間（秒）なければ、止まっている可能性を知らせる
_QUIET = 120
_DARKNESS = QColor(0, 0, 0, 185)
_BLOCKED = frozenset(
    {
        QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
        QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseMove, QEvent.Type.Wheel,
        QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.InputMethod,
        QEvent.Type.ShortcutOverride, QEvent.Type.Shortcut, QEvent.Type.ContextMenu,
        QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop,
        QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd,
        QEvent.Type.TabletPress, QEvent.Type.TabletMove, QEvent.Type.TabletRelease,
    }
)  # fmt: skip


class _Guard(QObject):
    """許した部品のほかへの入力を捨てる。"""

    def __init__(self, parent: QObject, allowed: tuple[QWidget, ...]) -> None:
        super().__init__(parent)
        self._allowed = allowed

    def eventFilter(self, target: QObject, event: QEvent) -> bool:
        if event.type() not in _BLOCKED:
            return False
        # 窓を閉じるときの確認などは操作できるようにする。その間、下の画面は Qt が止める
        if QApplication.activeModalWidget():
            return False
        # ショートカットは部品以外にも届く。それ以外は、部品に届いた時点で止める
        if event.type() == QEvent.Type.Shortcut:
            return True
        return isinstance(target, QWidget) and target not in self._allowed


class WorkLock(QWidget):
    """窓全体を覆う暗い幕。表示している間は、強制解除のほかの操作を止める。"""

    def __init__(self, window: QMainWindow, release: Callable[[], object]) -> None:
        super().__init__(window)
        self.active = False
        self._confirming = False
        self._work = Work()
        self.title = QLabel("AI が作業中です")
        self.title.setStyleSheet("font-size: 40px; font-weight: bold; color: white;")
        self.text = QLabel()
        self.text.setStyleSheet("font-size: 18px; color: white;")
        # AI が渡した文字列を、書式として解釈させない
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.detail = QLabel()
        self.ask = QPushButton("強制解除")
        self.accept = QPushButton("解除する")
        self.cancel = QPushButton("やめる")
        self.ask.clicked.connect(lambda: self._confirm(True))
        self.accept.clicked.connect(lambda: release())
        self.cancel.clicked.connect(lambda: self._confirm(False))
        buttons = QHBoxLayout()
        buttons.addStretch()
        for button in (self.ask, self.accept, self.cancel):
            button.setMinimumSize(120, 34)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            buttons.addWidget(button)
        buttons.addStretch()
        layout = QVBoxLayout(self)
        layout.addStretch()
        for label in (self.title, self.text, self.detail):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setWordWrap(True)
            layout.addWidget(label)
        layout.addSpacing(24)
        layout.addLayout(buttons)
        layout.addStretch()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._guard = _Guard(self, (self.ask, self.accept, self.cancel))
        describe(self, LOCK)
        self.hide()

    def start(self) -> None:
        """入力を止める。途中のダイアログとメニューは、何も選ばずに閉じる。"""
        self.active = True
        self._confirming = False
        _close_popups()
        self.fit()
        self.show()
        self.raise_()
        self.setFocus()
        # すべての部品の入力が通るため、必要な間だけ組み込む
        QApplication.instance().installEventFilter(self._guard)

    def stop(self) -> None:
        self.active = False
        QApplication.instance().removeEventFilter(self._guard)
        self.hide()

    def fit(self) -> None:
        self.setGeometry(self.parentWidget().rect())

    def show_work(self, work: Work) -> None:
        self._work = work
        self.text.setText(work.text)
        quiet = work.quiet >= _QUIET
        if self._confirming:
            detail = "AI の作業が続いている場合、AI は次の変更で止まります。\n解除しますか？"
        else:
            detail = f"経過 {int(work.elapsed) // 60} 分 {int(work.elapsed) % 60:02d} 秒"
            if quiet:
                detail += (
                    f"\nAI の最後の操作から {int(work.quiet) // 60} 分が過ぎました。"
                    f"{TIMEOUT // 60} 分になると、自動で解除します。"
                )
        self.detail.setText(detail)
        color = "#ffc860" if quiet or self._confirming else "#cccccc"
        self.detail.setStyleSheet(f"font-size: 14px; color: {color};")
        self.ask.setVisible(not self._confirming)
        self.accept.setVisible(self._confirming)
        self.cancel.setVisible(self._confirming)

    def _confirm(self, confirming: bool) -> None:
        self._confirming = confirming
        self.show_work(self._work)

    def paintEvent(self, event: QPaintEvent) -> None:
        QPainter(self).fillRect(self.rect(), _DARKNESS)


def _close_popups() -> None:
    for find in (QApplication.activePopupWidget, QApplication.activeModalWidget):
        # 閉じられない部品があっても、止まらないようにする
        for _ in range(10):
            widget = find()
            # 書き出しは AI の作業に影響しないため、途中で中止させない
            if widget is None or (isinstance(widget, ExportDialog) and widget.exporting):
                break
            widget.close()
