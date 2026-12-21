"""ボタンや入力欄の説明（TIPS）。"""

import json

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLabel,
    QLineEdit,
    QToolButton,
    QWidget,
)

from retro_music_master.gui import tips
from retro_music_master.gui.dialogs import ExpressionDialog, FolderDialog, KeysDialog, SongDialog
from retro_music_master.gui.export import ExportDialog
from retro_music_master.gui.help import AboutDialog, LicenseDialog
from retro_music_master.gui.main_window import MainWindow
from retro_music_master.gui.patterns import PatternChoice, PatternDialog
from retro_music_master.gui.settings import settings_folder
from retro_music_master.gui.tips import Tips, action_message, message
from retro_music_master.software import load_software


@pytest.fixture(autouse=True)
def enabled():
    yield
    Tips.enabled = True


def missing(root):
    """説明のない部品を返す。Qt が内部で作る、文字も名前もない部品は除く。"""
    found = []
    for widget in root.findChildren(QWidget):
        if not isinstance(widget, QAbstractButton | QComboBox | QLineEdit | QAbstractSpinBox):
            continue
        inner = widget.objectName().startswith(("qt_", "Scroll"))
        blank = isinstance(widget, QAbstractButton) and not widget.text()
        if not widget.toolTip() and not inner and not blank:
            name = widget.text() if isinstance(widget, QAbstractButton) else ""
            found.append((type(widget).__name__, name))
    return found


def send(widget, kind):
    QApplication.sendEvent(widget, QEvent(kind))


def shown(window):
    """見えている説明の文を返す。出ていなければ None とする。"""
    label = window.findChild(QLabel, "tips")
    return label.text() if label and label.isVisible() else None


def button(root, text):
    return next(item for item in root.findChildren(QToolButton) if item.text() == text)


def test_every_control_has_tip(window):
    assert missing(window) == []
    # 一覧のボタンは、曲を変えるたびに作り直す
    window._tracks.duplicate()
    QApplication.processEvents()
    assert missing(window) == []
    assert "トラック" in button(window._tracks, "削除").toolTip()
    assert "音色" in button(window._tones, "削除").toolTip()


def test_dialogs(window):
    state, software = window._state, load_software()
    tracks = state.song["tracks"]
    drum = next(track for track in tracks if track["type"] == "drum")
    dialogs = [
        SongDialog(window, state),
        *(ExpressionDialog(window, state, track) for track in tracks),
        KeysDialog(window, drum, [tone["id"] for tone in state.song["tones"]]),
        FolderDialog(window, "保存", "曲", window._session.folder),
        PatternDialog(window, state, PatternChoice()),
        ExportDialog(window, state.content, window._session.path, window._settings),
        AboutDialog(window, software),
        LicenseDialog(window, software),
    ]
    for dialog in dialogs:
        assert missing(dialog) == [], type(dialog).__name__
        dialog.done(0)
    popup = window._tones.open_presets("PSG")
    assert missing(popup) == []
    popup.close()


def test_every_menu_item_has_tip(window):
    window._state.set_span(None)
    names = [action for menu in window.menuBar().actions() for action in menu.menu().actions()]
    items = [action for action in names if not action.isSeparator() and not action.menu()]
    assert [action.text() for action in items if not action_message(action)] == []


def test_shows_at_once_and_hides(window):
    save = button(window, "保存")
    send(save, QEvent.Type.Enter)
    assert shown(window) == "曲を保存します（Ctrl+S）"
    send(save, QEvent.Type.Leave)
    assert shown(window) is None
    send(save, QEvent.Type.Enter)
    send(save, QEvent.Type.Hide)
    assert shown(window) is None


def test_does_not_take_mouse_or_focus(window):
    send(button(window, "開く"), QEvent.Type.Enter)
    flags = window.findChild(QLabel, "tips").windowFlags()
    assert flags & Qt.WindowType.WindowTransparentForInput
    assert flags & Qt.WindowType.WindowDoesNotAcceptFocus
    assert window._tips_box.focusPolicy() == Qt.FocusPolicy.NoFocus


def test_reason_only_while_disabled(window):
    undo = button(window, "↶ 元に戻す")
    assert "今は使えません: 取り消せる操作がありません" in message(undo)
    window._tracks.duplicate()
    assert undo.isEnabled() and message(undo) == "直前の操作を取り消します（Ctrl+Z）"


def test_dialog_specific_tip_wins(window):
    """「OK」のように共通の文字のボタンは、画面ごとの説明を優先する。"""
    dialog = FolderDialog(window, "保存", "", window._session.folder)
    accept = next(item for item in dialog.findChildren(QAbstractButton) if item.text() == "OK")
    assert "曲のフォルダを作ります" in message(accept) and "今は使えません" in message(accept)
    dialog.close()


def test_menu_and_box_follow_each_other(window, monkeypatch):
    action, box = window.tips_action, window._tips_box
    assert action.isChecked() and box.isChecked() and box.parent() is window.statusBar()
    send(button(window, "開く"), QEvent.Type.Enter)
    box.click()
    assert shown(window) is None and not action.isChecked()
    send(button(window, "開く"), QEvent.Type.Enter)
    assert shown(window) is None
    action.trigger()
    assert box.isChecked() and Tips.enabled
    action.trigger()
    monkeypatch.setattr(window._session, "confirm_leaving", lambda: True)
    window.close()
    saved = json.loads((settings_folder() / "settings.json").read_text(encoding="utf-8"))
    assert saved["tips"] is False
    other = MainWindow()
    assert not other.tips_action.isChecked() and not other._tips_box.isChecked()
    assert not Tips.enabled
    monkeypatch.setattr(other._session, "confirm_leaving", lambda: True)
    other.close()


def test_wide_area_waits(window):
    """目盛りなどでは、操作の邪魔にならないよう、重ねた瞬間には出さない。"""
    ruler = window._roll.ruler
    send(ruler, QEvent.Type.Enter)
    assert ruler.property("area") and shown(window) is None
    assert not Tips.shared().eventFilter(ruler, QEvent(QEvent.Type.ToolTip))
    window._tips_box.click()
    assert Tips.shared().eventFilter(ruler, QEvent(QEvent.Type.ToolTip))


def test_hidden_while_other_application_is_used(window, monkeypatch):
    """他のアプリの使用中に説明を出すと、主画面がダイアログの手前に回り込む。"""
    target = button(window, "開く")
    send(target, QEvent.Type.Enter)
    assert shown(window)
    QApplication.instance().applicationStateChanged.emit(Qt.ApplicationState.ApplicationInactive)
    assert shown(window) is None
    monkeypatch.setattr(tips, "_active", lambda: False)
    send(target, QEvent.Type.Enter)
    assert shown(window) is None
