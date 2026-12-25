"""曲を開いてから保存するまでの流れと、外部の更新、控えからの復旧。"""

import time
from collections.abc import Callable, Sequence
from enum import Enum, auto
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QDialog, QMessageBox, QPushButton, QWidget

from retro_music_master.gui.dialogs import FolderDialog, safe_name
from retro_music_master.gui.disk import Change, Content, DiskSong
from retro_music_master.gui.editor import Draft, Editor, first_message
from retro_music_master.gui.recovery import Backup, Recovery, remove, set_aside
from retro_music_master.gui.state import Shown
from retro_music_master.issues import FileError, Issue, IssueError, RevisionError
from retro_music_master.song.folder import SONG_EXTENSION, Tone, engine_warnings, import_tone
from retro_music_master.song.operations import Edited
from retro_music_master.song.samples import starter_song

TITLE = "RetroMusicMaster"
# 控えを残すまでの、最後の変更からの時間と、変更が続く場合の間隔（秒）
BACKUP_DELAY = 5.0
BACKUP_INTERVAL = 30.0


class Update(Enum):
    """画面の内容が変わった理由。"""

    OPENED = auto()
    EDITED = auto()
    RELOADED = auto()
    SAVED = auto()


class Choice(Enum):
    """利用者の選択。LATER は、決めずに今の画面へ戻ることを表す。"""

    LOAD = auto()
    SAVE_AS = auto()
    OVERWRITE = auto()
    SAVE = auto()
    DISCARD = auto()
    RESTORE = auto()
    LATER = auto()


class Session(QObject):
    """編集中の曲とファイルを結び付ける。画面には updated で変化を伝える。"""

    updated = Signal(object)
    # 文言と、自分で閉じるまで残すか
    noticed = Signal(str, bool)
    # 確認や保存先の画面を出す直前。どの曲のことか分かるよう、先にその曲を示すために使う
    asking = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._parent = parent
        self.editor = Editor()
        self._disk: DiskSong | None = None
        # 曲のファイルが壊れているか、見つからない間は True
        self._unreadable = False
        # 新しい曲フォルダを作る場所の候補
        self.folder = Path.home() / "Documents"
        # 別のタブで開いている曲かを返す関数
        self.is_used: Callable[[Path], bool] = lambda _: False
        # 別のタブを見ている間、画面の状態と、消していない知らせを残しておく
        self.shown: Shown | None = None
        self.notice = ""
        self._recovery = Recovery()
        self._recovery_failure: str | None = None
        self._changed_at: float | None = None
        self._backup_timer = QTimer(self, singleShot=True)
        self._backup_timer.timeout.connect(self._write_backup)

    @property
    def path(self) -> Path | None:
        return self.editor.path

    @property
    def untouched(self) -> bool:
        """始めたときのままの、まだ保存していない新しい曲かを返す。"""
        return self.path is None and not self.editor.dirty

    @property
    def suggested_path(self) -> Path:
        """曲の場所を返す。まだ保存していなければ、曲名から作った候補とする。"""
        name = safe_name(self.editor.song["name"])
        return self.path or self.folder / name / f"{name}{SONG_EXTENSION}"

    # ---- 開く ----

    def open(self, path: Path) -> bool:
        """曲を開く。開けない場合は理由を示し、今の曲を残す。未保存の変更は、呼ぶ側で確かめる。"""
        disk = DiskSong(path)
        try:
            content = disk.load()
        except IssueError as error:
            self.report("曲を開けませんでした。", error)
            return False
        self._leave()
        self._disk = disk
        self.folder = disk.path.parent.parent
        backup = self._choose_backup(disk.path)
        self._recovery.start(disk.path)
        self.editor.open(disk.path, content)
        messages = [issue.message for issue in engine_warnings(content.song)]
        if backup and backup.draft:
            self._recovery.adopt(backup.file)
            self._restore(backup.draft, content)
        else:
            self.updated.emit(Update.OPENED)
        messages += [issue.message for issue in self.editor.content.problems.values()]
        if messages:
            self.noticed.emit("\n".join(messages), True)
        return True

    def start(self) -> None:
        """まだ保存していない、新しい曲にする。保存先は、最初に保存するときに尋ねる。"""
        self._leave()
        self._disk, self._unreadable = None, False
        self.editor = Editor(Content(*starter_song("新しい曲")))
        self._recovery.start(None)
        self.updated.emit(Update.OPENED)

    def start_copy(self, source: Editor, name: str) -> None:
        """別の曲の今の内容を写した、まだ保存していない曲にする。"""
        self._leave()
        self._disk, self._unreadable = None, False
        self._recovery.start(None)
        song = {**source.song, "name": name, "revision": 1}
        self._restore(Draft(None, 1, song, tuple(source.content.tones.values())), None)

    def backups(self) -> list[Backup]:
        """使われていない控えを、新しい順にすべて返す。"""
        return self._recovery.backups()

    # ---- 編集 ----

    def apply(self, operations: list[dict[str, Any]], tones: Sequence[Tone] = ()) -> Edited:
        edited = self.editor.apply(operations, tones)
        self._edited()
        return edited

    def set_tone(self, identifier: str, path: Path) -> bool:
        try:
            self.editor.set_tone(import_tone(identifier, path))
        except IssueError as error:
            self.report("音色を登録できませんでした。", error)
            return False
        self._edited()
        return True

    def undo(self) -> None:
        if self.editor.undo():
            self._edited()

    def redo(self) -> None:
        if self.editor.redo():
            self._edited()

    # ---- 保存 ----

    def save(self) -> bool:
        if self.path is None:
            return self.save_as()
        if not self.editor.dirty and self.path.exists():
            return True
        try:
            self.editor.save()
        except RevisionError:
            return self._resolve()
        except IssueError as error:
            self.report("保存できませんでした。「別の曲フォルダに保存」も試してください。", error)
            return False
        return self._saved()

    def save_as(self) -> bool:
        name = self.editor.song["name"]
        title = "別の曲フォルダに保存" if self.path else "曲を保存"
        self.asking.emit()
        dialog = FolderDialog(self._parent, title, name, self.folder)
        while dialog.exec() == QDialog.DialogCode.Accepted:
            try:
                if self.is_used(dialog.path):
                    message = "同じ場所の曲を、別のタブで開いています。別の場所を指定してください。"
                    raise FileError([Issue("file_exists", message)])
                if dialog.name.text() != self.editor.song["name"]:
                    self.apply([{"op": "set", "path": "name", "value": dialog.name.text()}])
                self.editor.save_as(dialog.path)
            except IssueError as error:
                self.report("保存できませんでした。", error)
                continue
            assert self.path
            self._disk = DiskSong(self.path)
            self.folder = self.path.parent.parent
            self._recovery.clear()
            self._recovery.start(self.path)
            return self._saved()
        return False

    def confirm_leaving(self) -> bool:
        """未保存の変更があれば、保存、破棄、取りやめを尋ねる。続けてよければ True を返す。"""
        if not self.editor.dirty:
            return True
        choice = self.ask(
            f"「{self.editor.song['name']}」に、保存していない変更があります。",
            "",
            {Choice.SAVE: "保存", Choice.DISCARD: "破棄"},
        )
        if choice is Choice.SAVE:
            return self.save()
        return choice is Choice.DISCARD

    def discard(self) -> bool:
        """未保存の変更を捨て、最後に保存した内容に戻す。"""
        if self._disk is None:
            self.start()
            return True
        try:
            content = self._disk.load()
        except IssueError as error:
            self.report("曲を開けませんでした。", error)
            return False
        self._leave()
        self._unreadable = False
        self._recovery.start(self._disk.path)
        self.editor.open(self._disk.path, content)
        self.updated.emit(Update.OPENED)
        return True

    def close(self) -> None:
        """編集を終える。未保存の変更は、確かめた後のため残さない。"""
        self._leave()

    # ---- 外部の更新 ----

    def check_disk(self, ask: bool = True) -> None:
        """外部で更新されていれば読み直す。未保存の変更があれば、どちらを残すかを尋ねる。

        ask が偽なら、未保存の変更がある間は調べず、尋ねられるようになるまで待つ。
        """
        if self._recovery.failure != self._recovery_failure:
            self._recovery_failure = self._recovery.failure
            if self._recovery_failure:
                message = f"編集内容の控えを残せません。{self._recovery_failure}"
                self.noticed.emit(message, True)
        if self._disk is None or (self.editor.dirty and not ask):
            return
        change, content = self._disk.poll()
        if change is Change.UPDATED:
            assert content
            if self.editor.is_saved(content):
                if self._unreadable:
                    self.noticed.emit("曲のファイルを、また読めるようになりました。", False)
            elif self.editor.dirty:
                self._resolve()
            else:
                self._reload(content)
            self._unreadable = False
        elif change is Change.INVALID:
            self._unreadable = True
            message = "更新された曲に誤りがあるため、表示中の内容を残しています。"
            self.noticed.emit(f"{message}\n{self._disk.error}", True)
        elif change is Change.MISSING:
            self._unreadable = True
            message = (
                "曲のファイルが見つかりません。表示中の内容を残しています。"
                "保存すると、同じ場所に作り直します。"
            )
            self.noticed.emit(f"{message}\n{self._disk.path}", True)

    def _resolve(self) -> bool:
        """外部の更新と、この画面の変更のどちらを残すかを尋ねる。保存できれば True を返す。"""
        choice = self.ask(
            "この曲は、画面で編集している間に外部で更新されました。",
            "「AI の版を読み込む」を選んでも、元に戻す操作で自分の版に戻せます。",
            {
                Choice.LOAD: "AI の版を読み込む",
                Choice.SAVE_AS: "別の曲フォルダに保存…",
                Choice.OVERWRITE: "自分の版で上書き",
            },
        )
        try:
            if choice is Choice.LOAD:
                assert self._disk
                self._reload(self._disk.load())
            elif choice is Choice.SAVE_AS:
                return self.save_as()
            elif choice is Choice.OVERWRITE:
                self.editor.overwrite()
                return self._saved()
            else:
                message = "外部の更新を反映していません。保存するときに、もう一度選べます。"
                self.noticed.emit(message, True)
        except IssueError as error:
            self.report("処理できませんでした。", error)
        return False

    def _reload(self, content: Content) -> None:
        self.editor.reload(content)
        self._track_changes()
        self.updated.emit(Update.RELOADED)

    # ---- 控え ----

    def _choose_backup(self, path: Path) -> Backup | None:
        return next(filter(self.ask_backup, self._recovery.backups(path)), None)

    def ask_backup(self, backup: Backup) -> bool:
        """控えを復旧するかを尋ねる。"""
        if backup.draft is None:
            set_aside(backup.file)
            message = f"編集内容の控えが壊れているため、復旧できません。\n{backup.error}"
            self.noticed.emit(message, True)
            return False
        choice = self.ask(
            f"「{backup.draft.song['name']}」に、保存されていない編集内容の控えがあります。",
            f"控えの日時: {backup.saved_at:%Y-%m-%d %H:%M:%S}\n曲: {backup.draft.path or 'まだ保存していない曲'}",
            {Choice.RESTORE: "復旧する", Choice.DISCARD: "破棄する"},
        )
        if choice is Choice.DISCARD:
            remove(backup.file)
        return choice is Choice.RESTORE

    def open_backup(self, backup: Backup) -> None:
        """控えの内容を、未保存の変更として開く。"""
        draft = backup.draft
        assert draft
        self._leave()
        content: Content | None = None
        self._disk = DiskSong(draft.path) if draft.path else None
        try:
            if self._disk:
                content = self._disk.load()
                self.folder = self._disk.path.parent.parent
        except IssueError as error:
            message = f"元の曲を読めないため、控えの内容だけを表示しています。\n{error}"
            self.noticed.emit(message, True)
        self._recovery.start(draft.path)
        self._recovery.adopt(backup.file)
        self._restore(draft, content)

    def _restore(self, draft: Draft, content: Content | None) -> None:
        self.editor.restore(draft, content)
        self._track_changes()
        self.updated.emit(Update.OPENED)
        if content and content.song["revision"] != draft.revision:
            self._resolve()

    def _track_changes(self) -> None:
        """未保存の変更があれば、控えを残す予定を立てる。"""
        if not self.editor.dirty:
            self._backup_timer.stop()
            self._changed_at = None
            self._recovery.clear()
            return
        now = time.monotonic()
        if self._changed_at is None:
            self._changed_at = now
        rest = BACKUP_INTERVAL - (now - self._changed_at)
        self._backup_timer.start(round(max(0.0, min(BACKUP_DELAY, rest)) * 1000))

    def _write_backup(self) -> None:
        if self._recovery.write(self.editor.draft()):
            self._changed_at = None
        else:
            self._backup_timer.start(1000)

    # ---- 共通の処理 ----

    def _edited(self) -> None:
        self._track_changes()
        self.updated.emit(Update.EDITED)

    def _saved(self) -> bool:
        self._track_changes()
        self.updated.emit(Update.SAVED)
        return True

    def _leave(self) -> None:
        """今の曲の控えを消し、別の画面でも開けるようにする。"""
        self._backup_timer.stop()
        self._changed_at = None
        self._recovery.clear()
        self._recovery.finish()

    def ask(self, message: str, detail: str, choices: dict[Choice, str]) -> Choice:
        self.asking.emit()
        box = QMessageBox(QMessageBox.Icon.Question, TITLE, message, parent=self._parent)
        box.setInformativeText(detail)
        buttons: dict[QPushButton, Choice] = {}
        for choice, label in choices.items():
            buttons[box.addButton(label, QMessageBox.ButtonRole.ActionRole)] = choice
        later = box.addButton("キャンセル", QMessageBox.ButtonRole.RejectRole)
        box.setEscapeButton(later)
        box.setDefaultButton(next(iter(buttons)))
        box.exec()
        clicked = box.clickedButton()
        return next((item for button, item in buttons.items() if button is clicked), Choice.LATER)

    def report(self, message: str, error: IssueError) -> None:
        self.asking.emit()
        box = QMessageBox(QMessageBox.Icon.Warning, TITLE, message, parent=self._parent)
        box.setInformativeText(first_message(error, 5))
        box.exec()
