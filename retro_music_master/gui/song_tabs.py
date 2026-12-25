"""開いている曲のタブ。曲ごとに Session を持ち、その中の 1 つを画面に示す。"""

import os
import re
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QTabBar, QWidget

from retro_music_master.gui.session import Session, Update
from retro_music_master.gui.tips import CLOSE_TAB, describe

MAXIMUM_SONGS = 16
# タブに示す曲名の幅の上限（ピクセル）。長い名前は途中を省く
_NAME_WIDTH = 180


class SongTabs(QTabBar):
    """曲を開く、切り替える、閉じる操作と、すべての曲に対する保存と確認。"""

    # 別の曲に切り替える直前と直後。直前では、まだ前の曲が current のままになる
    switching = Signal()
    switched = Signal()
    # 曲の Session を添えて、変化と知らせを伝える
    updated = Signal(object, object)
    noticed = Signal(object, str, bool)
    closed = Signal()
    # 右クリックした曲を示した後に、画面全体での位置を伝える
    menu_requested = Signal(QPoint)

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self._window = window
        # タブと同じ順に並べる
        self.sessions: list[Session] = []
        self.current = self._create_session(Path.home() / "Documents")
        self.setDocumentMode(True)
        self.setExpanding(False)
        self.setMovable(True)
        self.setTabsClosable(True)
        self.setUsesScrollButtons(True)
        self.setElideMode(Qt.TextElideMode.ElideNone)
        # 押した後も、Space などを画面全体の操作に使う
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tabMoved.connect(lambda old, new: self.sessions.insert(new, self.sessions.pop(old)))
        self.currentChanged.connect(self._choose)
        self.tabCloseRequested.connect(lambda index: self.close_song(self.sessions[index]))

    @property
    def unsaved(self) -> list[Session]:
        return [session for session in self.sessions if session.editor.dirty]

    @property
    def can_duplicate(self) -> bool:
        """始めたときのままの新しい曲と、上限まで開いている間は、複製できない。"""
        return not self.current.untouched and len(self.sessions) < MAXIMUM_SONGS

    # ---- 開く、切り替える、閉じる ----

    def create(self) -> bool:
        """新しい曲を始める。表示中の曲が新しいままなら、それを使う。"""
        if self.current.untouched:
            return True
        if not self._has_room():
            return False
        self._create_session(self.current.folder).start()
        return True

    def duplicate(self) -> bool:
        """表示中の曲の複製を、新しいタブに作る。未保存の変更も写し、元の曲は変えない。"""
        if not self.can_duplicate:
            return False
        source = self.current.editor
        # 複製をさらに複製しても、(1)(1) とせずに番号を進める
        base = re.sub(r"\([0-9]+\)$", "", source.song["name"]) or source.song["name"]
        names = {session.editor.song["name"] for session in self.sessions}
        number = next(n for n in range(1, MAXIMUM_SONGS + 1) if f"{base}({n})" not in names)
        self._create_session(self.current.folder).start_copy(source, f"{base}({number})")
        return True

    def open(self, path: Path) -> bool:
        """曲を開く。すでに開いていれば、そのタブへ切り替える。"""
        known = self.find(path)
        if known:
            self.activate(known)
            return True
        if self.current.untouched:
            return self.current.open(path)
        if not self._has_room():
            return False
        session = self._create_session(self.current.folder)
        if not session.open(path):
            session.deleteLater()
            return False
        return True

    def find(self, path: Path) -> Session | None:
        key = _key(path)
        return next((item for item in self.sessions if item.path and _key(item.path) == key), None)

    def recover(self) -> None:
        """起動したときに、残っている控えを 1 つずつ、復旧するかを尋ねる。"""
        for backup in self.current.backups():
            draft = backup.draft
            if draft and draft.path and self.find(draft.path):
                continue
            if not self.current.ask_backup(backup):
                continue
            if self.current.untouched:
                self.current.open_backup(backup)
            elif self._has_room():
                self._create_session(self.current.folder).open_backup(backup)
            else:
                return

    def activate(self, session: Session) -> None:
        """曲を画面に示す。まだ開き終えていない曲では、何もしない。"""
        if session is self.current or session not in self.sessions:
            return
        self.switching.emit()
        self.current = session
        self._select()
        self.switched.emit()

    def step(self, count: int) -> None:
        """count だけ右のタブへ切り替える。端の次は、反対の端とする。"""
        index = self.sessions.index(self.current) + count
        self.activate(self.sessions[index % len(self.sessions)])

    def close_song(self, session: Session) -> bool:
        """曲を閉じる。最後の 1 つを閉じたら、新しい曲にする。"""
        before = self.current
        if not session.confirm_leaving():
            return False
        if len(self.sessions) == 1:
            session.start()
            return True
        index = self.sessions.index(session)
        if before is session:
            before = self.sessions[index + 1 if index + 1 < len(self.sessions) else index - 1]
        self.activate(before)
        self._remove(session)
        return True

    def close_others(self) -> bool:
        """表示中の曲だけを残す。1 つでも取りやめたら、すべての曲を残す。"""
        kept = self.current
        others = [session for session in self.sessions if session is not kept]
        if not all(session.confirm_leaving() for session in others):
            return False
        self.activate(kept)
        for session in others:
            self._remove(session)
        return True

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        index = self.tabAt(event.pos())
        if index >= 0:
            # どの曲への操作か分かるよう、先にその曲を示す
            self.activate(self.sessions[index])
            self.menu_requested.emit(event.globalPos())

    # ---- すべての曲 ----

    def save_all(self) -> bool:
        """変化のあった曲をすべて保存する。取りやめた曲があっても、残りの曲は保存する。"""
        before = self.current
        for session in self.unsaved:
            session.save()
        self.activate(before)
        return not self.unsaved

    def discard_all(self) -> bool:
        """すべての曲の未保存の変更を捨てる。"""
        return all([session.discard() for session in self.unsaved])

    def confirm_leaving(self) -> bool:
        """未保存の曲ごとに、扱いを尋ねる。取りやめたら、残りは尋ねずに False を返す。"""
        return all(session.confirm_leaving() for session in list(self.sessions))

    def close_all(self) -> None:
        for session in self.sessions:
            session.close()

    # ---- 内部の処理 ----

    def _create_session(self, folder: Path) -> Session:
        """曲を扱うものを作る。タブは、開き終えたときに加える。"""
        session = Session(self._window)
        session.folder = folder
        session.is_used = lambda path: self.find(path) not in (None, session)
        session.updated.connect(lambda update: self._update(session, update))
        session.noticed.connect(
            lambda message, lasting: self.noticed.emit(session, message, lasting)
        )
        session.asking.connect(lambda: self.activate(session))
        return session

    def _remove(self, session: Session) -> None:
        """表示していない曲を、確かめ終えた後に取り除く。"""
        index = self.sessions.index(session)
        session.close()
        self.blockSignals(True)
        self.sessions.pop(index)
        self.removeTab(index)
        self.blockSignals(False)
        self._select()
        session.deleteLater()
        self.closed.emit()

    def _has_room(self) -> bool:
        if len(self.sessions) < MAXIMUM_SONGS:
            return True
        message = f"同時に開ける曲は {MAXIMUM_SONGS} 曲までです。使わない曲を閉じてください。"
        self.noticed.emit(self.current, message, False)
        return False

    def _choose(self, index: int) -> None:
        if 0 <= index < len(self.sessions):
            self.activate(self.sessions[index])

    def _select(self) -> None:
        self.blockSignals(True)
        self.setCurrentIndex(self.sessions.index(self.current))
        self.blockSignals(False)

    def _update(self, session: Session, update: Update) -> None:
        if session not in self.sessions:
            if session is not self.current:
                self.switching.emit()
            self.current = session
            self.sessions.append(session)
            self.blockSignals(True)
            index = self.addTab("")
            self.blockSignals(False)
            self._select()
            button = self.tabButton(index, QTabBar.ButtonPosition.RightSide)
            if button:
                button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                describe(self, special=((button, CLOSE_TAB),))
        self._show_name(session)
        self.updated.emit(session, update)

    def _show_name(self, session: Session) -> None:
        name, index = session.editor.song["name"], self.sessions.index(session)
        text = self.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, _NAME_WIDTH)
        # & は、そのままではショートカットの印として扱われる
        text = text.replace("&", "&&")
        self.setTabText(index, f"{text}*" if session.editor.dirty else text)
        self.setTabToolTip(index, f"{name}\n{session.path or 'まだ保存していない曲'}")


def _key(path: Path) -> str:
    return os.path.normcase(path.resolve())
