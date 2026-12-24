"""AI が作業を始めるときに、未保存の変更の扱いを尋ねる。動作は documents/06-GUI.md に示す。"""

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox

from retro_music_master import work
from retro_music_master.issues import IssueError

START, DISCARD, REFUSE = "保存して始める", "保存せずに始める", "始めさせない"
_FAILED = (
    "画面の変更を保存できなかったため、作業を始められません。"
    "利用者に確かめてから、やり直してください。"
)
_REFUSED = "画面で、作業の開始が取り消されました。利用者に確かめてから、やり直してください。"


class StartRequest(QObject):
    """未保存の変更がある間は目印を残し、AI の要求があれば尋ねる。"""

    def __init__(
        self,
        window: QMainWindow,
        unsaved: Callable[[], bool],
        name: Callable[[], str],
        save: Callable[[], bool],
        discard: Callable[[], bool],
        notify: Callable[[str], object],
    ) -> None:
        super().__init__(window)
        self._window = window
        self._unsaved, self._name = unsaved, name
        self._save, self._discard, self._notify = save, discard, notify
        self._mark = work.Unsaved()
        self._token = ""
        self.box: QMessageBox | None = None

    def track(self) -> None:
        """未保存の変更の有無を、AI のコマンドから分かるようにする。"""
        # 答えの処理が終わるまでは、途中の状態で作業を始めさせない
        if not self._token:
            self._mark.hold(self._unsaved())

    def stop(self) -> None:
        self._token = ""
        if self.box:
            self.box.done(0)
        self._mark.hold(False)

    def check(self, current: work.Work) -> None:
        """待っているコマンドがあれば尋ねる。待つのをやめたら、確認を閉じる。"""
        waiting = current.state is work.State.REQUESTED
        if self._token:
            if self.box and (not waiting or current.token != self._token):
                self.box.done(0)
            return
        self.track()
        busy = (
            QApplication.activeModalWidget()
            or QApplication.activePopupWidget()
            or QApplication.mouseButtons() != Qt.MouseButton.NoButton
        )
        if waiting and self._mark.held and not busy:
            self._ask(current)

    def _ask(self, current: work.Work) -> None:
        self._token = current.token
        box = QMessageBox(self._window)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("AI の作業の開始")
        # AI が渡した文字列を、書式として解釈させない
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(
            "AI が作業を始めようとしていますが、保存していない変更があります。\n保存しますか？"
        )
        box.setInformativeText(
            f"AI の作業: {current.text}\n保存していない変更: {self._name()}\n\n"
            f"「{DISCARD}」を選ぶと、保存していない変更は画面から消えます。"
        )
        for label in (START, DISCARD, REFUSE):
            button = box.addButton(label, QMessageBox.ButtonRole.ActionRole)
            if label == START:
                box.setDefaultButton(button)
            elif label == REFUSE:
                box.setEscapeButton(button)
        box.finished.connect(lambda _: self._answer(current))
        self.box = box
        # 答えを待つ間も AI の様子を調べられるよう、開いたまま戻る
        box.open()
        QApplication.alert(self._window)

    def _answer(self, current: work.Work) -> None:
        assert self.box
        box, self.box = self.box, None
        clicked = box.clickedButton()
        choice = clicked.text() if clicked else ""
        box.deleteLater()
        if not self._token:
            return
        try:
            latest = work.read()
            if latest.state is not work.State.REQUESTED or latest.token != current.token:
                self._notify("AI が待つのをやめたため、作業は始まっていません")
            elif choice == START:
                if not self._save() or self._unsaved():
                    work.refuse(current.token, _FAILED)
            elif choice == DISCARD:
                if not self._discard():
                    work.refuse(current.token, _FAILED)
            else:
                work.refuse(current.token, _REFUSED)
                self._notify("AI の作業を始めさせませんでした")
        except IssueError as error:
            self._notify(error.issues[0].message)
        finally:
            self._token = ""
            self.track()
