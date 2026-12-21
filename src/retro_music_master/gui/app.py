"""GUI の起動。"""

import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QTimer, QTranslator
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from retro_music_master.gui.main_window import MainWindow

ICON = Path(__file__).with_name("icon.png")


def _separate_taskbar_button() -> None:
    """タスクバーで Python と別のアプリとして扱わせ、窓のアイコンを表示させる。"""
    if sys.platform != "win32":
        return
    import ctypes

    # 失敗しても Python のアイコンになるだけなので、結果は確かめない
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
        ctypes.c_wchar_p("RetroMusicMaster.Gui")
    )


def run(path: Path | None, ready: Callable[[], None]) -> int:
    """画面を表示し、閉じられるまで待つ。表示できた時点で ready を呼ぶ。"""
    # 窓を作る前に行わないと効かない
    _separate_taskbar_button()
    application = QApplication(sys.argv[:1])
    application.setApplicationName("RetroMusicMaster")
    # ダイアログにも同じアイコンが付くよう、アプリ全体に設定する
    application.setWindowIcon(QIcon(str(ICON)))
    # ダイアログのボタンなど、Qt が用意する文言も日本語にする
    translator = QTranslator()
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load("qtbase_ja", folder):
        application.installTranslator(translator)
    window = MainWindow()
    window.show()
    QTimer.singleShot(0, ready)
    # 開けない場合や控えがある場合の表示も、画面が出た後に行う
    QTimer.singleShot(0, lambda: window.open(path) if path else window.recover())
    return application.exec()
