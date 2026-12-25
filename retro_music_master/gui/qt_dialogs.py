"""ファイルとフォルダを選ぶ画面。Qt の同じ名前の関数の代わりに使う。

Qt は、これらの画面を破棄するときに、最後に見た場所を、レジストリの QtProject（ほかの OS では
利用者の設定フォルダ）に書く。止める設定がないため、書かれた直後に、破棄する前の内容へ戻す。
次に使うために残す値は、ツールのフォルダの .system に保存する。
"""

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QFileDialog
from shiboken6 import delete

from retro_music_master.system_folder import system_folder

QT_KEY = "Software\\QtProject"
FOLDER = "folder"


def _store() -> QSettings:
    return QSettings(str(system_folder() / "Dialogs.ini"), QSettings.Format.IniFormat)


def read_registry(path: str | None = None) -> dict[str, dict[str, tuple[Any, int]]]:
    """{キー: {名前: (値, 型)}}。親を先に並べる。"""
    import winreg

    path = path or QT_KEY
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            keys, count, _ = winreg.QueryInfoKey(key)
            values = [winreg.EnumValue(key, i) for i in range(count)]
            names = [winreg.EnumKey(key, i) for i in range(keys)]
    except FileNotFoundError:
        return {}
    found = {path: {name: (value, kind) for name, value, kind in values}}
    for name in names:
        found |= read_registry(path + "\\" + name)
    return found


def restore_registry(before: dict[str, dict[str, tuple[Any, int]]]) -> None:
    import winreg

    after = read_registry()
    for path in reversed(after):
        if path not in before:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
    for path, values in before.items():
        now = after.get(path, {})
        if path in after and now == values:
            continue
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
            for name in now.keys() - values.keys():
                winreg.DeleteValue(key, name)
            for name, (value, kind) in values.items():
                if now.get(name) != (value, kind):
                    winreg.SetValueEx(key, name, 0, kind, value)


@contextmanager
def untouched() -> Iterator[None]:
    """この間に Qt が書いた内容を取り消す。ほかの Qt のアプリの記録は変えない。"""
    if sys.platform == "win32":
        before = read_registry()
        try:
            yield
        finally:
            restore_registry(before)
        return
    store = QSettings(QSettings.Scope.UserScope, "QtProject")
    store.setFallbacksEnabled(False)
    values = {key: store.value(key) for key in store.allKeys()}
    try:
        yield
    finally:
        store.sync()
        for key in store.allKeys():
            if key not in values:
                store.remove(key)
        for key, value in values.items():
            if store.value(key) != value:
                store.setValue(key, value)
        store.sync()
        if not values:
            Path(store.fileName()).unlink(missing_ok=True)


def _close(dialog: QFileDialog) -> None:
    with untouched():
        delete(dialog)


class FileDialog:
    """QFileDialog の静的関数と同じ引数と戻り値を持つ。場所を省くと、前に選んだ場所から始める。"""

    Option = QFileDialog.Option

    @staticmethod
    def _run(parent, caption, directory, filters, mode, options, *, save=False) -> tuple[list[str], str]:
        dialog = QFileDialog(parent, caption, "", filters)
        try:
            dialog.setFileMode(mode)
            if options is not None:
                dialog.setOptions(options)
            if save:
                dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
            place = Path(directory) if directory else None
            name = ""
            if place and not place.is_dir():
                place, name = place.parent if place.is_absolute() else None, place.name
            dialog.setDirectory(str(place) if place else _store().value(FOLDER, "", str))
            if save and name:
                dialog.selectFile(name)
            paths = dialog.selectedFiles() if dialog.exec() else []
            chosen = dialog.selectedNameFilter() if paths else ""
        finally:
            _close(dialog)
        if paths:
            path = Path(paths[0])
            folder = path if mode == QFileDialog.FileMode.Directory else path.parent
            _store().setValue(FOLDER, str(folder))
        return paths, chosen

    @staticmethod
    def getOpenFileName(parent=None, caption="", directory="", filter="", *, options=None) -> tuple[str, str]:
        mode = QFileDialog.FileMode.ExistingFile
        paths, chosen = FileDialog._run(parent, caption, directory, filter, mode, options)
        return (paths[0] if paths else ""), chosen

    @staticmethod
    def getOpenFileNames(parent=None, caption="", directory="", filter="", *, options=None) -> tuple[list[str], str]:
        mode = QFileDialog.FileMode.ExistingFiles
        return FileDialog._run(parent, caption, directory, filter, mode, options)

    @staticmethod
    def getSaveFileName(parent=None, caption="", directory="", filter="", *, options=None) -> tuple[str, str]:
        mode = QFileDialog.FileMode.AnyFile
        paths, chosen = FileDialog._run(parent, caption, directory, filter, mode, options, save=True)
        return (paths[0] if paths else ""), chosen

    @staticmethod
    def getExistingDirectory(parent=None, caption="", directory="") -> str:
        mode, options = QFileDialog.FileMode.Directory, QFileDialog.Option.ShowDirsOnly
        paths, _ = FileDialog._run(parent, caption, directory, "", mode, options)
        return paths[0] if paths else ""
