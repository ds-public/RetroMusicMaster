"""画面での編集、保存、同時編集、控えからの復旧を、画面を出さずに確かめる。"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from gui_helpers import LEFT, NONE, RIGHT, change, wait
from helpers import TONES

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFileSystemModel,
    QMenu,
    QMessageBox,
    QToolBar,
)
from shiboken6 import delete

from retro_music_master.gui import dialogs, main_window, panels, ruler, theme
from retro_music_master.gui import session as session_module
from retro_music_master.gui.dialogs import FolderDialog, KeysDialog, SongDialog
from retro_music_master.gui.export import ExportDialog
from retro_music_master.gui.main_window import MainWindow
from retro_music_master.gui.qt_dialogs import FileDialog, untouched
from retro_music_master.gui.session import Choice
from retro_music_master.gui.settings import settings_folder
from retro_music_master.gui.state import Placement
from retro_music_master.song.folder import load_song
from retro_music_master.song.operations import apply_operations
from retro_music_master.song.presets import load_presets

CONTROL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
ACCEPTED = QDialog.DialogCode.Accepted


def standard(name):
    """標準の音色を、ID で選ぶ。"""
    return next(preset for preset in load_presets("Standard") if preset.name == name)


def spot(window, tick, pitch):
    """音符の表示の中での、位置と音高に当たる点を返す。"""
    view = window._roll.view
    return QPoint(round(view.x(tick)), round(view.y(pitch) + view.key_height / 2))


def drag(widget, start, end, modifiers=NONE, button=LEFT):
    QTest.mousePress(widget, button, modifiers, start)
    for part in (1, 2, 3):
        place = start + (end - start) * part / 3
        QTest.mouseMove(widget, place)
    QTest.mouseRelease(widget, button, modifiers, end)


def answer(monkeypatch, window, *choices):
    """選択画面に、順に答える。尋ねられた文言を返す。"""
    asked, rest = [], list(choices)

    def ask(message, _detail, offered):
        asked.append(message)
        choice = rest.pop(0)
        assert choice in offered or choice is Choice.LATER
        return choice

    monkeypatch.setattr(window._session, "ask", ask)
    return asked


def stored(path):
    return json.loads(path.read_text(encoding="utf-8"))


def same_except(before, after, *names):
    """指定した項目のほかは変わっていないことを確かめる。"""
    assert {k: v for k, v in before.items() if k not in names} == {
        k: v for k, v in after.items() if k not in names
    }


# ---- 音符 ----


def test_add_move_resize_and_undo(window):
    state, notes = window._state, window._roll.notes
    before = state.song
    count = len(state.track["notes"])
    # 主旋律の最初の音符より前は空いている
    place = spot(window, 130, 72)
    # 押しただけ、ダブルクリックだけでは加えない
    QTest.mouseClick(notes, LEFT, NONE, place)
    QTest.mouseDClick(notes, LEFT, NONE, place)
    QTest.mouseRelease(notes, LEFT, NONE, place)
    assert state.song is before
    drag(notes, place, spot(window, 230, 72))
    added = state.note
    assert (added["start"], added["length"], added["pitch"]) == (120, 120, 72)
    assert len(state.track["notes"]) == count + 1
    window._values.length.setValue(60)
    assert state.note["length"] == 60
    window._values.length.setValue(120)
    identifier = added["id"]

    drag(notes, spot(window, 180, 72), spot(window, 60, 74))
    assert (state.note["id"], state.note["start"], state.note["pitch"]) == (identifier, 0, 74)
    right = spot(window, 120, 74) - QPoint(1, 0)
    drag(notes, right, spot(window, 240, 74))
    assert state.note["length"] == 240

    # 5 回の編集を順に取り消すと、元の内容に戻る
    for _ in range(5):
        QTest.keyClick(window, Qt.Key.Key_Z, CONTROL)
    same_except(before, state.song, "next_note")
    assert not window._session.editor.dirty and not window.undo_action.isEnabled()
    for _ in range(5):
        QTest.keyClick(window, Qt.Key.Key_Y, CONTROL)
    assert next(n for n in state.track["notes"] if n["id"] == identifier)["length"] == 240
    assert window.windowTitle().startswith("*")


def test_drag_to_add_a_note(window):
    """押したマスから離したマスまでの長さにする。左へも延ばせ、Alt ではスナップしない。"""
    state, notes = window._state, window._roll.notes
    state.apply([{"op": "remove_notes", "ids": [n["id"] for n in state.track["notes"]]}])

    def added(start, end):
        drag(notes, spot(window, start, 72), spot(window, end, 72))
        return state.note["start"], state.note["length"]

    assert added(970, 1500) == (960, 600)
    # 右から左へ。高さは、押した場所のままとする
    assert added(3100, 2650) == (2640, 480)
    # QTest の移動にはキーを添えられないため、イベントを直接送る
    alt = Qt.KeyboardModifier.AltModifier
    QTest.mousePress(notes, LEFT, alt, spot(window, 4000, 72))
    place = QPointF(spot(window, 4333, 72))
    move = QEvent.Type.MouseMove
    event = QMouseEvent(move, place, notes.mapToGlobal(place), Qt.MouseButton.NoButton, LEFT, alt)
    QApplication.sendEvent(notes, event)
    QTest.mouseRelease(notes, LEFT, alt, place.toPoint())
    start, length = state.note["start"], state.note["length"]
    assert abs(start - 4000) < 20 and abs(length - 333) < 40 and start % 120
    # 続けて置く 2 回目の押下は、ダブルクリックとして届いても、ドラッグとして扱う
    first = spot(window, 5050, 72)
    QTest.mouseDClick(notes, LEFT, NONE, first)
    QTest.mouseMove(notes, first + QPoint(8, 0))
    QTest.mouseMove(notes, spot(window, 5390, 72))
    QTest.mouseRelease(notes, LEFT, NONE, spot(window, 5390, 72))
    assert (state.note["start"], state.note["length"]) == (5040, 360)
    assert len(state.track["notes"]) == 4
    # 取りやめると、何も加えない
    before = state.song
    QTest.mousePress(notes, LEFT, NONE, spot(window, 6000, 72))
    QTest.mouseMove(notes, spot(window, 6500, 72))
    assert notes._drag.placements
    QTest.keyClick(window, Qt.Key.Key_Escape)
    QTest.mouseRelease(notes, LEFT, NONE, spot(window, 6500, 72))
    assert state.song is before


def test_right_button_only_selects(window):
    """右ボタンのドラッグは、音符の上から始めても範囲を選ぶだけで、メニューも出さない。"""
    state, notes = window._state, window._roll.notes
    before, first = state.song, state.track["notes"][0]
    place = spot(window, first["start"] + first["length"] / 3, first["pitch"])
    state.select({state.track["notes"][1]["id"]})
    drag(notes, place, place + QPoint(6, 0), button=RIGHT)
    assert not notes.findChildren(QMenu)
    assert state.selected == {first["id"]} and state.song is before
    # 左のドラッグの途中で押しても、混ざらない
    QTest.mousePress(notes, LEFT, NONE, place)
    QTest.mousePress(notes, RIGHT, NONE, place)
    assert notes._drag.kind == "move"
    QTest.mouseRelease(notes, RIGHT, NONE, place)
    assert notes._drag.kind == "move"
    QTest.mouseRelease(notes, LEFT, NONE, place)
    assert notes._drag is None and state.song is before


def note_menu(window, place):
    """右クリックで出たメニューの項目を、名前で引けるようにして返す。"""
    notes = window._roll.notes
    QTest.mouseClick(notes, RIGHT, NONE, place)
    (menu,) = notes.findChildren(QMenu)
    assert menu.isVisible()
    items = {item.text(): item for item in menu.actions() if item.text()}
    yield items
    menu.close()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not notes.findChildren(QMenu)


def choose(window, place, name):
    for items in note_menu(window, place):
        items[name].trigger()


def test_note_menu(window):
    state = window._state
    state.apply([{"op": "remove_notes", "ids": [n["id"] for n in state.track["notes"]]}])
    empty = spot(window, 2000, 70)
    before = state.song
    for items in note_menu(window, empty):
        assert list(items) == ["貼り付け"] and not items["貼り付け"].isEnabled()
    note = {"start": 0, "length": 360, "pitch": 72, "velocity": 77}
    state.apply([{"op": "add_notes", "track": state.track["id"], "notes": [note]}])
    state.select(())
    place = spot(window, 100, 72)
    for items in note_menu(window, place):
        assert list(items) == ["コピー", "複製", "切り取り"]
        assert state.note["pitch"] == 72
    # 複製は、同じ高さと長さで、すぐ後ろに作る
    choose(window, place, "複製")
    made = state.note
    assert (made["start"], made["length"], made["pitch"]) == (360, 360, 72)
    choose(window, place, "コピー")
    # 貼り付けは、押したマスと高さから始める
    choose(window, empty, "貼り付け")
    made = state.note
    assert (made["start"], made["length"], made["pitch"]) == (1920, 360, 70)
    assert made["velocity"] == 77 and len(state.track["notes"]) == 3
    choose(window, empty, "切り取り")
    assert len(state.track["notes"]) == 2
    # 切り取った音符は、貼り付けられる
    choose(window, empty, "貼り付け")
    assert (state.note["start"], state.note["pitch"], state.note["velocity"]) == (1920, 70, 77)
    window._actions.delete()
    # 選択中の 1 つを押したときは、まとめて扱い、間隔と音程の差を保つ
    state.select([n["id"] for n in state.track["notes"]])
    choose(window, place, "コピー")
    assert len(state.selected) == 2
    choose(window, empty, "貼り付け")
    assert [(n["start"], n["pitch"]) for n in state.selected_notes()] == [(1920, 70), (2280, 70)]
    assert state.song is not before


def test_notes_are_translucent(window):
    """設置した音符の下に、背景の色が透ける。"""
    state, notes = window._state, window._roll.notes
    note = state.track["notes"][0]
    place = spot(window, note["start"] + note["length"] / 2, note["pitch"])
    state.set_options(show_others=False)
    ratio = notes.devicePixelRatio()
    shown = notes.grab().toImage().pixelColor(place * ratio)
    color = notes._color()
    assert shown != color and shown.lightness() > color.lightness()
    assert abs(shown.red() - (color.red() * 0.8 + 255 * 0.2)) < 12


def test_notes_extend_the_fixed_end(window):
    """曲末を指定した後でも、超える音符を置け、曲末はその小節の終わりまで延びる。"""
    state, notes, view = window._state, window._roll.notes, window._roll.view
    end, bar = state.end, state.meters.bar_start(2)
    state.apply([
        {"op": "set", "path": "length", "value": end},
        {"op": "remove_notes", "ids": [n["id"] for n in state.track["notes"]]},
    ])  # fmt: skip
    fixed = state.song

    def undo():
        """音符と曲末が、1 回で元に戻ることを確かめる。"""
        window._session.undo()
        same_except(fixed, state.song, "next_note")

    view.move(tick=end - bar, row=119 - 60)
    # 曲末をまたぐ音符と、曲末より後だけの音符
    for start, stop in ((end - 100, end + 470), (end + bar + 10, end + bar + 470)):
        drag(notes, spot(window, start, 50), spot(window, stop, 50))
        assert state.note["pitch"] == 50 and state.note["start"] + state.note["length"] > end
        assert state.song["length"] == end + bar * (1 if start < end else 2)
        undo()
    # 移動、長さ、貼り付け、複製も同じにする
    note = {"start": end - 480, "length": 480, "pitch": 50, "velocity": 90}
    state.apply([{"op": "add_notes", "track": state.track["id"], "notes": [note]}])
    fixed = state.song
    identifier = next(n["id"] for n in state.track["notes"] if n["pitch"] == 50)
    state.select({identifier})
    drag(notes, spot(window, end - 300, 50), spot(window, end + 660, 50))
    assert state.note["start"] == end + 480 and state.end == end + bar
    undo()
    window._values.length.setValue(960)
    assert state.note["length"] == 960 and state.end == end + bar
    undo()
    # 数値欄の開始位置は、小節と拍で入力する
    window._values.start.setText(state.meters.text(end + bar))
    window._values.start.editingFinished.emit()
    assert state.note["start"] == end + bar and state.end == end + bar * 2
    undo()
    window._actions.duplicate()
    assert state.note["start"] == end and state.end == end + bar
    undo()
    state.select({identifier})
    window._actions.copy()
    window._actions.paste_at(end + bar * 2 + 5, 50)
    assert state.note["start"] == end + bar * 2 and state.end == end + bar * 3
    undo()
    # 足りている間は、曲末を変えない
    state.select({identifier})
    window._actions.move(-480, 0)
    assert state.song["length"] == end
    # 曲の長さの上限は、そのまま守る
    before = state.song
    assert not window._actions.move(3_000_000, 0)
    assert state.song is before and "1200 秒" in window._notice.text()


def test_overlap_is_refused(window):
    """単音のトラックで重なる位置へは動かせず、曲も変わらない。"""
    state, notes = window._state, window._roll.notes
    first, second = state.track["notes"][:2]
    before = state.song
    start = spot(window, first["start"] + first["length"] / 3, first["pitch"])
    end = spot(window, second["start"] + first["length"] / 3, first["pitch"])
    QTest.mousePress(notes, LEFT, NONE, start)
    QTest.mouseMove(notes, start + QPoint(6, 0))
    QTest.mouseMove(notes, end)
    assert notes._drag.valid is False and not window.grab().isNull()
    QTest.mouseRelease(notes, LEFT, NONE, end)
    assert state.song is before
    assert "変更できません" in window._notice.text()


def test_select_several_copy_and_paste(window):
    state, notes = window._state, window._roll.notes
    first, second, third = state.track["notes"][:3]
    middle = [spot(window, n["start"] + n["length"] / 3, n["pitch"]) for n in (first, second)]
    QTest.mouseClick(notes, LEFT, NONE, middle[0])
    QTest.mouseClick(notes, LEFT, SHIFT, middle[1])
    assert state.selected == {first["id"], second["id"]}
    QTest.mouseClick(notes, LEFT, SHIFT, middle[1])
    assert state.selected == {first["id"]}
    # 右ボタンのドラッグでの範囲選択
    high = max(n["pitch"] for n in (first, second, third)) + 1
    low = min(n["pitch"] for n in (first, second, third)) - 1
    drag(notes, spot(window, 30, high), spot(window, third["start"] + 5, low), button=RIGHT)
    assert state.selected == {first["id"], second["id"], third["id"]}

    count = len(state.track["notes"])
    QTest.keyClick(window, Qt.Key.Key_C, CONTROL)
    window.seek(0)
    # Ctrl+V はマウスの位置を使うため、再生位置へは「編集」の項目で貼り付ける
    window._paste_at_playhead()
    copied = state.selected_notes()
    assert len(state.track["notes"]) == count + 3 and copied[0]["start"] == 0
    assert [n["pitch"] for n in copied] == [n["pitch"] for n in (first, second, third)]
    QTest.keyClick(window, Qt.Key.Key_Up, SHIFT)
    assert [n["pitch"] for n in state.selected_notes()] == [n["pitch"] + 12 for n in copied]
    window._values.change.setValue(-10)
    window._values.change.editingFinished.emit()
    assert [n["velocity"] for n in state.selected_notes()] == [n["velocity"] - 10 for n in copied]
    QTest.keyClick(window, Qt.Key.Key_Delete)
    assert len(state.track["notes"]) == count and not state.selected


def test_cancel_a_drag(window):
    state, notes = window._state, window._roll.notes
    note = state.track["notes"][0]
    before = state.song
    start = spot(window, note["start"] + note["length"] / 3, note["pitch"])
    QTest.mousePress(notes, LEFT, NONE, start)
    QTest.mouseMove(notes, start + QPoint(0, 10))
    QTest.mouseMove(notes, start + QPoint(0, 40))
    QTest.keyClick(window, Qt.Key.Key_Escape)
    QTest.mouseRelease(notes, LEFT, NONE, start + QPoint(0, 40))
    assert state.song is before


def test_keys_in_a_field_do_not_edit_notes(window):
    """数値欄で入力している間は、画面全体のキー操作をしない。"""
    state = window._state
    note = state.track["notes"][0]
    state.select({note["id"]})
    box = window._values.velocity
    box.setFocus()
    assert QApplication.focusWidget() is box
    value = box.value()
    QTest.keyClick(box, Qt.Key.Key_Up)
    assert state.note["pitch"] == note["pitch"] and state.note["velocity"] == value + 1
    QTest.keyClick(window._values.pitch, Qt.Key.Key_Space)
    assert not window._engine.status().playing
    window.seek(480)
    QTest.keyClick(window._values.pitch, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
    assert state.tick == 480
    window._values.pitch.setFocus()
    window._values.pitch.setText("C6")
    QTest.keyClick(window._values.pitch, Qt.Key.Key_Return)
    assert state.note["pitch"] == 84
    # 確定した後は、音符のキー操作に戻る
    QTest.keyClick(window, Qt.Key.Key_Down)
    assert state.note["pitch"] == 83
    window._values.start.setText("どこか")
    window._values.start.editingFinished.emit()
    assert "変更できません" in window._notice.text()
    assert window._values.start.text() == state.meters.text(state.note["start"])


# ---- 曲線、目盛り、曲 ----


def test_edit_velocity_and_curves(window):
    state, changes = window._state, window._roll.changes
    note = state.track["notes"][0]
    x = round(window._roll.view.x(note["start"])) + 1
    top = QPoint(x, round(changes._y(note["velocity"])))
    drag(changes, top, QPoint(x, round(changes._y(60))))
    assert abs(state.track["notes"][0]["velocity"] - 60) <= 2

    changes.set_kind("pitch_curve")
    changes.set_points([], None)
    height = changes.height()
    QTest.mouseDClick(changes, LEFT, NONE, QPoint(x + 60, height // 3))
    assert len(changes.points) == 1 and state.point == 0
    window._values.value.setValue(-1.5)
    window._values.join.setCurrentIndex(window._values.join.findData("step"))
    tick = changes.points[0][0]
    assert state.track["pitch_curve"] == [[tick, -1.5, "step"]]
    window._values.place.setText("2:1")
    window._values.place.editingFinished.emit()
    assert changes.points[0][0] == 1920
    start = QPoint(round(window._roll.view.x(1920)), round(changes._y(-1.5)))
    drag(changes, start, QPoint(start.x(), round(changes._y(0))))
    assert abs(changes.points[0][1]) < 0.1
    # 点を選んでいる間の Delete は、音符ではなく点を消す
    count = len(state.track["notes"])
    QTest.keyClick(window, Qt.Key.Key_Delete)
    assert changes.points == [] and len(state.track["notes"]) == count
    changes.set_kind("volume_curve")
    changes.add_point_at(480)
    assert state.track["volume_curve"] == [[480, 1.0, "linear"]]


def test_edit_tempo_meter_and_loop(window, monkeypatch):
    state, view = window._state, window._roll.ruler
    monkeypatch.setattr(ruler, "ask_tempo", lambda *_: 90.5)
    monkeypatch.setattr(ruler, "ask_meter", lambda *_: (3, 4))
    view.edit_tempo(1920)
    assert [(item["start"], item["bpm"]) for item in state.song["tempos"]][1] == (1920, 90.5)
    view.remove("tempos", 1920)
    assert len(state.song["tempos"]) == 1
    view.edit_meter(0)
    assert (state.song["meters"][0]["beats"], state.meters.bar_start(2)) == (3, 1440)
    view.set_loop(1440)
    view.grab()
    mark = next(mark for mark in view._marks if mark.kind == "loop_start")
    # 文字の幅に左右されないよう、旗をつかむ
    start = QPoint(round(mark.area.left()) + 4, round(mark.area.center().y()))
    shift = round(480 * window._roll.view.scale)
    drag(view, start, QPoint(round(window._roll.view.x(1440)) + shift, start.y()))
    assert state.song["loop_start"] == 1920
    view.set_loop(None)
    assert state.song["loop_start"] is None


def test_song_settings(window, monkeypatch):
    results = iter((ACCEPTED, ACCEPTED))

    def run(dialog):
        dialog.name.setText("新しい名前")
        dialog.memo.setPlainText("改行\nあり")
        dialog.automatic.setChecked(False)
        result = next(results)
        # 1回目は読めない位置で断られ、入力を残してもう一度開く
        dialog.length.setText("x" if dialog.length.text() != "x" else "20:1")
        return result

    monkeypatch.setattr(SongDialog, "exec", run)
    window.edit_song()
    song = window._state.song
    assert (song["name"], song["memo"], song["length"]) == ("新しい名前", "改行\nあり", 36480)
    assert next(results, None) is None
    window._volume.setValue(0.5)
    assert window._state.song["volume"] == 0.5


def test_maximum_time(window, monkeypatch):
    """最大時間は曲ごとに 1～20 分で決め、超える変更を断る。"""
    state = window._state
    assert state.song["maximum_minutes"] == 20
    box = SongDialog(window, state).maximum
    assert (box.minimum(), box.maximum(), box.singleStep(), box.value()) == (1, 20, 1, 20)

    # 画面の下のボタンから開く
    answers = iter((3, 1))

    def run(dialog):
        dialog.maximum.setValue(next(answers))
        return ACCEPTED

    monkeypatch.setattr(SongDialog, "exec", run)
    assert window._song_button.isVisible() and window._song_button.parent() is window.statusBar()
    QTest.mouseClick(window._song_button, LEFT)
    assert state.song["maximum_minutes"] == 3
    # 120 BPM の 4/4 なら、3 分は 90 小節
    state.apply([{"op": "set", "path": "tempos", "value": [{"start": 0, "bpm": 120}]}])
    bar = state.meters.bar_start(2)
    assert bar == 1920
    assert state.apply([{"op": "set", "path": "length", "value": bar * 90}])
    before = state.song
    note = Placement(bar * 90, 480, 50)
    assert not window._actions.add([note])
    assert state.song is before and "最大時間の 3 分" in window._notice.text()

    # 今の曲より短い時間は断り、入力を残してもう一度開く
    def shorten(dialog):
        if "最大時間の 1 分" in window._notice.text():
            assert dialog.maximum.value() == 1
            return QDialog.DialogCode.Rejected
        dialog.maximum.setValue(next(answers))
        return ACCEPTED

    monkeypatch.setattr(SongDialog, "exec", shorten)
    window.edit_song()
    assert state.song is before and next(answers, None) is None
    window._session.save()
    assert load_song(window._session.path)["maximum_minutes"] == 3


def test_song_dialog_keeps_untouched_values(window):
    assert SongDialog(window, window._state).values() == {}


def test_dialog_names():
    assert dialogs.safe_name('戦闘: "序" / 1. ') == "戦闘_ _序_ _ 1"


# ---- トラックと音色 ----


def test_edit_tracks(window):
    state, panel = window._state, window._tracks
    names = [track["id"] for track in state.song["tracks"]]
    panel.add("tone")
    assert state.track["id"] == "track1" and state.song["tracks"][-1] is state.track
    panel.move(-1)
    assert [track["id"] for track in state.song["tracks"]][-2] == "track1"
    panel.remove()
    assert [track["id"] for track in state.song["tracks"]] == names
    state.select_track(names[0])
    source = state.track
    panel.duplicate()
    copied = state.track
    assert copied["id"] not in names and len(copied["notes"]) == len(source["notes"])
    same_except(source, copied, "id", "name", "notes")
    assert not {n["id"] for n in copied["notes"]} & {n["id"] for n in source["notes"]}


def order(window):
    return [track["id"] for track in window._state.song["tracks"]]


def row_place(table, row, part=0.5):
    """名前の欄の中で、行の上端からの割合に当たる点を返す。"""
    return QPoint(20, table.rowViewportPosition(row) + round(table.rowHeight(row) * part))


def test_drag_tracks(window):
    """上下のドラッグで順番が変わり、選択は動かしたトラックに残る。"""
    state, table = window._state, window._tracks._table
    names = order(window)
    assert len(names) >= 3
    view, last = table.viewport(), len(names) - 1

    drag(view, row_place(table, 0), row_place(table, last, 0.9))
    assert order(window) == [*names[1:], names[0]]
    assert state.track_id == names[0] and table.currentRow() == last
    # 1 回の操作で元に戻る
    QTest.keyClick(window, Qt.Key.Key_Z, CONTROL)
    assert order(window) == names

    drag(view, row_place(table, last), row_place(table, 0, 0.1))
    assert order(window) == [names[last], *names[:last]]
    QTest.keyClick(window, Qt.Key.Key_Z, CONTROL)
    # 隣の行の中央を越えると、入れ替わる
    drag(view, row_place(table, 1), row_place(table, 0, 0.3))
    assert order(window) == [names[1], names[0], *names[2:]]
    QTest.keyClick(window, Qt.Key.Key_Z, CONTROL)

    # 隣の行の中央を越えなければ変わらず、通った行も選ばない
    song = state.song
    drag(view, row_place(table, 1), row_place(table, 2, 0.3))
    assert state.song is song and state.track_id == names[1]
    QTest.mouseClick(view, LEFT, NONE, row_place(table, 2))
    assert state.song is song and state.track_id == names[2]


def test_cancel_track_drag(window):
    """Esc と曲の変更で、ドラッグを取りやめる。"""
    state, table = window._state, window._tracks._table
    names, view = order(window), table.viewport()
    for stop in (
        lambda: QTest.keyClick(window, Qt.Key.Key_Escape),
        lambda: window._volume.setValue(0.5),
    ):
        QTest.mousePress(view, LEFT, NONE, row_place(table, 0))
        QTest.mouseMove(view, row_place(table, 1, 0.9))
        assert table._line.isVisible()
        stop()
        assert not table._line.isVisible()
        QTest.mouseMove(view, row_place(table, 2, 0.9))
        QTest.mouseRelease(view, LEFT, NONE, row_place(table, 2, 0.9))
        assert order(window) == names and state.track_id == names[0]


def test_drag_scrolls_to_hidden_tracks(window):
    state, panel = window._state, window._tracks
    for _ in range(10):
        panel.add("tone")
    table, view = panel._table, panel._table.viewport()
    table.setFixedHeight(150)
    QApplication.processEvents()
    bar = table.verticalScrollBar()
    bar.setValue(0)
    name = order(window)[0]
    QTest.mousePress(view, LEFT, NONE, row_place(table, 0))
    bottom = QPoint(20, view.height() - 2)
    QTest.mouseMove(view, bottom)
    wait(lambda: bar.value() == bar.maximum())
    QTest.mouseRelease(view, LEFT, NONE, bottom)
    assert order(window)[-1] == name and state.track_id == name


def test_track_menu_moves(window):
    """端のトラックでは、その先へ動かす項目を使えない。"""
    state, panel = window._state, window._tracks
    names = order(window)

    def actions():
        return {action.text(): action for action in panel._menu().actions()}

    def enabled():
        found = actions()
        return found["1つ上に移動"].isEnabled(), found["1つ下に移動"].isEnabled()

    state.select_track(names[0])
    assert enabled() == (False, True)
    state.select_track(names[-1])
    assert enabled() == (True, False)
    state.select_track(names[1])
    assert enabled() == (True, True)
    actions()["1つ上に移動"].trigger()
    assert order(window)[:2] == [names[1], names[0]] and state.track_id == names[1]
    actions()["1つ下に移動"].trigger()
    assert order(window) == names


def test_play_a_track_alone(window):
    """右クリックの「単独で再生」は、一覧の消音と単独を変えずに、止めるまでそのトラックだけを鳴らす。"""
    state, engine, panel = window._state, window._engine, window._tracks
    first, second, third = order(window)[:3]

    def play(name):
        state.select_track(name)
        action = panel._menu().actions()[-1]
        assert action.text() == "単独で再生" and panel._menu().actions()[-2].isSeparator()
        action.trigger()

    def stop():
        QTest.keyClick(window, Qt.Key.Key_Space)
        engine.fill(4410)
        window._refresh_playback()
        assert not engine.status().playing

    def struck(name):
        return panel._table.item(order(window).index(name), 0).font().strikeOut()

    state.set_muted(second, True)
    state.set_soloed(first, True)
    window.seek(960)
    # 消音にしたトラックも鳴らし、今の位置から始める
    play(second)
    assert engine.status().playing and engine.status().tick == 960
    assert engine._mask == (frozenset(), {second}) and struck(first) and not struck(second)
    assert (state.muted, state.soloed) == ({second}, {first})
    # 再生中なら、止めずに切り替える
    play(third)
    assert engine.status().playing and engine._mask[1] == {third}
    stop()
    assert engine._mask == ({second}, {first}) and not struck(first) and struck(second)
    # 次の再生は、一覧の設定に従う
    QTest.keyClick(window, Qt.Key.Key_Space)
    assert engine.status().playing and engine._mask == ({second}, {first})
    # 再生中に一覧で切り替えると、一覧の設定に戻る
    play(third)
    panel._table.cellWidget(order(window).index(first), 2).click()
    assert engine.status().playing and engine._mask == ({second}, frozenset())
    stop()


def test_play_alone_ends_with_the_track(window):
    """単独で再生しているトラックを消すと、残りのトラックを鳴らす。"""
    state, engine = window._state, window._engine
    name = order(window)[0]
    window.play_alone(name)
    state.select_track(name)
    window._tracks.remove()
    assert name not in order(window)
    assert state.alone is None and engine._mask == (frozenset(), frozenset())


def test_edit_track_values_in_the_table(window):
    """一覧の中の欄で、すべての項目を変えられる。"""
    state, table = window._state, window._tracks._table
    other = next(
        tone["id"] for tone in state.song["tones"] if tone["id"] != state.track["tone"]
    )
    for column, name, value in (
        (0, "name", "旋律"), (3, "tone", other), (4, "mode", "poly"),
        (5, "volume", 0.25), (6, "pan", -0.5), (7, "midi_program", 12),
    ):  # fmt: skip
        delegate, index = table.itemDelegate(), table.model().index(0, column)
        editor = delegate.createEditor(table.viewport(), None, index)
        delegate.setEditorData(editor, index)
        if hasattr(editor, "findData"):
            editor.setCurrentIndex(editor.findData(value))
        elif hasattr(editor, "setValue"):
            editor.setValue(value)
        else:
            editor.setText(value)
        delegate.setModelData(editor, table.model(), index)
        assert state.song["tracks"][0][name] == value
        editor.hide()


def test_mono_shows_the_overlapping_notes(window):
    state = window._state
    chords = next(
        track
        for track in state.song["tracks"]
        if track["type"] == "tone"
        and len({note["start"] for note in track["notes"]}) < len(track["notes"])
    )
    window._tracks.set_value(chords, "mode", "mono")
    assert state.track_id == chords["id"] and state.track["mode"] == "poly"
    assert state.selected and "変更できません" in window._notice.text()


def test_edit_drum_keys(window, monkeypatch):
    state = window._state
    drum = next(track for track in state.song["tracks"] if track["type"] == "drum")
    state.select_track(drum["id"])
    unused = [tone["id"] for tone in state.song["tones"]]

    def run(dialog):
        assert dialog.values() == drum["keys"]
        dialog.add_key()
        dialog.table.cellWidget(dialog.table.rowCount() - 1, 3).setValue(0.4)
        return ACCEPTED

    monkeypatch.setattr(KeysDialog, "exec", run)
    window._tracks.edit_keys()
    assert len(state.track["keys"]) == len(drum["keys"]) + 1
    added = next(key for key in state.track["keys"] if key not in drum["keys"])
    assert added["volume"] == 0.4 and added["tone"] in unused


def test_register_and_replace_tones(window, song, monkeypatch):
    state, panel = window._state, window._tones
    source = next(TONES.glob("*.rtone.json"))
    monkeypatch.setattr(
        panels.QInputDialog, "getText", lambda *_, text="", **__: ("added_tone", True)
    )
    panel.register_files([source])
    assert state.content.tones["added_tone"].content == source.read_bytes()
    # 保存するまで、曲フォルダには何も書かない
    assert "added_tone" not in song.read_text(encoding="utf-8")
    files = set((song.parent / "tones").iterdir())
    assert window._session.save()
    assert len(set((song.parent / "tones").iterdir()) - files) == 1
    panel._table.selectRow(panel._table.rowCount() - 1)
    panel.remove()
    assert "added_tone" not in state.content.tones
    panel._table.selectRow(0)
    panel.remove()
    assert "変更できません" in window._notice.text()


# ---- 保存と聞き比べ ----


def test_save_matches_the_commands(window, song):
    """画面で変えた結果は、同じ操作をコマンドで行った結果と同じになる。"""
    before = load_song(song)
    note = before["tracks"][0]["notes"][0]
    window._state.select({note["id"]})
    QTest.keyClick(window, Qt.Key.Key_Up)
    operation = {"op": "move_notes", "ids": [note["id"]], "ticks": 0, "semitones": 1}
    expected = apply_operations(before, [operation]).song
    QTest.keyClick(window, Qt.Key.Key_S, CONTROL)
    after = load_song(song)
    assert after == {**expected, "revision": before["revision"] + 1}
    assert not window._session.editor.dirty and "*" not in window.windowTitle()
    # 自分の保存は、外部の更新として扱わない
    window._hide_notice()
    window._check_disk()
    assert window._notice.isHidden() and window.undo_action.isEnabled()


def test_compare_with_the_original(window):
    engine, state = window._engine, window._state
    original = state.song
    note = state.track["notes"][0]
    state.select({note["id"]})
    QTest.keyClick(window, Qt.Key.Key_Up)
    edited = state.song
    loaded = []
    load = engine.load

    def record(song, *arguments, **options):
        loaded.append(song)
        load(song, *arguments, **options)

    engine.load = record
    QTest.keyClick(window, Qt.Key.Key_C)
    assert loaded[-1] is original and state.song is edited
    # 編集すると、今の曲に戻る
    QTest.keyClick(window, Qt.Key.Key_Down)
    assert loaded[-1] is state.song and not window.compare_action.isChecked()


def test_create_and_save_as(window, song, tmp_path, monkeypatch):
    monkeypatch.setattr(FolderDialog, "exec", lambda dialog: ACCEPTED)
    window._session.folder = tmp_path
    before = song.read_bytes()
    window._state.select({window._state.track["notes"][0]["id"]})
    QTest.keyClick(window, Qt.Key.Key_Up)
    assert window._session.save_as()
    copied = window._session.path
    assert copied != song and copied.exists() and song.read_bytes() == before
    assert stored(copied)["tracks"][0]["notes"] == window._state.song["tracks"][0]["notes"]


@pytest.fixture
def unsaved(application, tmp_path, monkeypatch):
    """起動した直後の、まだ保存していない曲を開いた画面。"""
    monkeypatch.setenv("RMM_SYSTEM", str(tmp_path / "RetroMusicMaster"))
    result = MainWindow()
    monkeypatch.setattr(result._device, "open", lambda: None)
    monkeypatch.setattr(result._device, "poll", lambda: True)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: pytest.fail(box.text()))
    result._session.folder = tmp_path
    result.show()
    result.resize(1400, 860)
    yield result
    monkeypatch.setattr(result._session, "confirm_leaving", lambda: True)
    result.close()


def test_compose_right_after_starting(unsaved, monkeypatch):
    """保存先を尋ねる画面もファイルを選ぶ画面も開かずに、音符、トラック、音色を加えられる。"""
    window, state = unsaved, unsaved._state
    for dialog in (FolderDialog, KeysDialog):
        monkeypatch.setattr(dialog, "exec", lambda _: pytest.fail("画面が開いた"))
    QApplication.processEvents()
    place = spot(window, 130, 60)
    assert window._roll.notes.rect().contains(place)
    drag(window._roll.notes, place, spot(window, 470, 60))
    assert (state.note["pitch"], state.note["length"]) == (60, 360)
    window._tracks.add("tone")
    window._tracks.add("drum")
    assert [key["tone"] for key in state.track["keys"]] == ["kick", "snare", "hat", "open_hat"]
    # 割り当てた鍵が見えていて、曲末より後にも音符を置ける
    place = spot(window, 3970, 36)
    assert window._roll.notes.rect().contains(place)
    drag(window._roll.notes, place, spot(window, 4075, 36))
    assert (state.note["start"], state.note["pitch"]) == (3960, 36)
    window._session.undo()
    # 音色の登録とトラックの追加は、1 回で取り消せる
    window._session.undo()
    assert len(state.song["tracks"]) == 2 and len(state.song["tones"]) == 1
    window._session.redo()
    window._tones.register_sample(standard("pad"))
    assert "pad" in state.content.tones and len(state.song["tones"]) == 6
    window._tones.register_sample(standard("pad"))
    assert len(state.song["tones"]) == 6 and "登録済み" in window._notice.text()
    window.toggle_play()
    assert window._engine.status().playing
    window._engine.stop()


def test_add_a_track_after_removing_every_tone(unsaved):
    window, state = unsaved, unsaved._state
    window._tracks.remove()
    window._tones._table.selectRow(0)
    window._tones.remove()
    assert not state.song["tones"]
    window._tracks.add("tone")
    assert state.track["tone"] == "lead" and "lead" in state.content.tones


def test_first_save_asks_for_the_folder(unsaved, tmp_path, monkeypatch):
    window = unsaved
    window._volume.setValue(0.7)
    monkeypatch.setattr(FolderDialog, "exec", lambda _: QDialog.DialogCode.Rejected)
    assert not window._session.save()
    assert window._session.path is None and window._session.editor.dirty
    shown = []
    monkeypatch.setattr(FolderDialog, "exec", lambda dialog: shown.append(dialog) or ACCEPTED)
    assert window._session.save()
    path = tmp_path / "新しい曲" / "新しい曲.rmm.json"
    assert window._session.path == path and stored(path)["volume"] == 0.7
    assert len(list((path.parent / "tones").iterdir())) == 1
    assert window._settings.recent[0] == str(path)
    # 2 回目からは、尋ねずに上書きする
    window._volume.setValue(0.25)
    assert window._session.save() and stored(path)["volume"] == 0.25
    assert len(shown) == 1


def test_first_save_does_not_overwrite(unsaved, tmp_path, monkeypatch):
    """同じ名前の曲があれば、内容を残したまま選び直せる。"""
    other = tmp_path / "新しい曲" / "新しい曲.rmm.json"
    other.parent.mkdir()
    other.write_text("別の曲", encoding="utf-8")
    answers, reports = [ACCEPTED, QDialog.DialogCode.Rejected], []
    monkeypatch.setattr(FolderDialog, "exec", lambda _: answers.pop(0))
    monkeypatch.setattr(unsaved._session, "report", lambda *_: reports.append(1))
    unsaved._volume.setValue(0.7)
    assert not unsaved._session.save()
    assert reports and other.read_text(encoding="utf-8") == "別の曲"
    assert unsaved._session.path is None and unsaved._state.song["volume"] == 0.7


def test_leave_an_unsaved_song(unsaved, monkeypatch):
    # 何も変えていなければ、尋ねない
    asked = answer(monkeypatch, unsaved, Choice.LATER, Choice.DISCARD)
    tabs = unsaved._tabs
    assert tabs.close_song(tabs.current) and not asked
    unsaved._volume.setValue(0.7)
    assert not tabs.close_song(tabs.current) and unsaved._state.song["volume"] == 0.7
    assert tabs.close_song(tabs.current) and len(asked) == 2 and tabs.count() == 1
    assert unsaved._state.song["volume"] != 0.7 and unsaved._session.path is None


def test_recover_an_unsaved_song(unsaved, monkeypatch):
    """保存していない曲も、登録した音色ごと復旧できる。同時に開いた画面の控えとは混ざらない。"""
    folder = settings_folder() / "recovery"
    unsaved._volume.setValue(0.7)
    unsaved._tones.register_sample(standard("pad"))
    unsaved._session._write_backup()
    wait(lambda: list(folder.glob("*.recovery.json")))
    unsaved._session._recovery._writer.join()
    other = MainWindow()
    asked = answer(monkeypatch, other, Choice.RESTORE, Choice.DISCARD)
    other.recover()
    # 使用中の控えには触れない
    assert not asked
    # 異常終了と同じく、控えを残してロックだけを解く
    unsaved._session._recovery.finish()
    other.recover()
    assert len(asked) == 1 and other._session.path is None and other._session.editor.dirty
    assert other._state.song["volume"] == 0.7
    assert {"lead", "pad"} == set(other._state.content.tones)
    other.close()
    assert not list(folder.glob("*.recovery.json*"))


def test_confirm_before_leaving(window, song, monkeypatch):
    other = song.parent.parent / "other"
    shutil.copytree(song.parent, other)
    window._volume.setValue(0.5)
    asked = answer(monkeypatch, window, Choice.LATER, Choice.DISCARD)
    path, first = other / song.name, window._session
    # 別の曲を開くだけなら、尋ねない
    assert window.open(path) and window._session.path == path and not asked
    assert not window._tabs.close_song(first) and first in window._tabs.sessions
    assert window._tabs.close_song(first) and window._session.path == path
    assert len(asked) == 2 and stored(song)["volume"] != 0.5


# ---- 同時編集 ----


def edit_both(window, song):
    """画面と外部の両方で、別の項目を変える。"""
    window._volume.setValue(0.5)
    change(song, lambda document: document.update(name="外部の名前"))


def test_external_update_can_be_undone(window, song):
    before = window._state.song
    change(song, lambda document: document.update(name="外部の名前"))
    window._check_disk()
    assert window._state.song["name"] == "外部の名前"
    QTest.keyClick(window, Qt.Key.Key_Z, CONTROL)
    same_except(before, window._state.song, "revision", "next_note")
    # 戻した内容を保存すると、外部の更新の次の版になる
    revision = stored(song)["revision"]
    assert window._session.save() and stored(song)["revision"] == revision + 1


def test_conflict_load(window, song, monkeypatch):
    edit_both(window, song)
    answer(monkeypatch, window, Choice.LOAD)
    window._check_disk()
    assert window._state.song["name"] == "外部の名前" and window._state.song["volume"] != 0.5
    QTest.keyClick(window, Qt.Key.Key_Z, CONTROL)
    assert window._state.song["volume"] == 0.5


def test_conflict_overwrite(window, song, monkeypatch):
    edit_both(window, song)
    revision = stored(song)["revision"]
    answer(monkeypatch, window, Choice.OVERWRITE)
    window._check_disk()
    document = stored(song)
    assert (document["volume"], document["revision"]) == (0.5, revision + 1)
    assert document["name"] != "外部の名前" and not window._session.editor.dirty


def test_conflict_is_asked_again_when_saving(window, song, monkeypatch, tmp_path):
    edit_both(window, song)
    external = song.read_bytes()
    asked = answer(monkeypatch, window, Choice.LATER, Choice.SAVE_AS)
    window._check_disk()
    assert window._state.song["volume"] == 0.5 and song.read_bytes() == external
    monkeypatch.setattr(FolderDialog, "exec", lambda dialog: ACCEPTED)
    window._session.folder = tmp_path
    monkeypatch.setattr(FolderDialog, "path", tmp_path / "copy" / "copy.rmm.json")
    assert window._session.save()
    assert len(asked) == 2 and song.read_bytes() == external
    assert stored(window._session.path)["volume"] == 0.5


def test_save_after_the_file_was_removed(window, song):
    window._volume.setValue(0.5)
    song.unlink()
    window._check_disk()
    window._check_disk()
    assert "見つかりません" in window._notice.text()
    assert window._session.save() and stored(song)["volume"] == 0.5


def test_handover_between_ai_and_human(window, song, run):
    """要件定義書の受け渡しの検証例。両方の修正が残り、ほかの音符は変わらない。"""
    state = window._state
    before = load_song(song)
    melody, backing = before["tracks"][:2]
    target = [note for note in melody["notes"] if 1920 <= note["start"] < 3840][-1]
    state.select({target["id"]})
    QTest.keyClick(window, Qt.Key.Key_Up)
    window._values.length.setValue(target["length"] // 2)
    assert window._session.save()

    moved = [note["id"] for note in backing["notes"] if 5760 <= note["start"] < 7680]
    operation = {"op": "set_velocity", "ids": moved, "velocity": 33}
    revision = str(before["revision"] + 1)
    text = json.dumps({"operations": [operation]}).encode("utf-8")
    code, _ = run("edit", str(song), "--revision", revision, "--operations", "-", stdin=text)
    assert code == 0
    window._check_disk()
    assert state.highlighted == set(moved)

    expected = {note["id"]: note for track in before["tracks"] for note in track["notes"]}
    expected[target["id"]] = {
        **target,
        "pitch": target["pitch"] + 1,
        "length": target["length"] // 2,
    }
    for identifier in moved:
        expected[identifier] = {**expected[identifier], "velocity": 33}
    for after in (state.song, load_song(song)):
        assert {note["id"]: note for track in after["tracks"] for note in track["notes"]} == expected


# ---- 控え ----

_CRASH = """
import os, sys, time
from pathlib import Path
from PySide6.QtWidgets import QApplication
from retro_music_master.gui import session
from retro_music_master.gui.main_window import MainWindow
session.BACKUP_DELAY = 0.05
application = QApplication([])
window = MainWindow()
assert window.open(Path(sys.argv[1]))
window._volume.setValue(0.25)
limit = time.monotonic() + 20
folder = Path(sys.argv[2])
while not list(folder.glob("*.recovery.json")):
    assert time.monotonic() < limit
    application.processEvents()
os._exit(9)
"""


@pytest.fixture
def crashed(application, song, tmp_path, monkeypatch):
    """未保存の変更があるまま強制終了した状態を作り、控えのフォルダを返す。"""
    monkeypatch.setenv("RMM_SYSTEM", str(tmp_path / "settings" / "RetroMusicMaster"))
    folder = settings_folder() / "recovery"
    command = [sys.executable, "-c", _CRASH, str(song), str(folder)]
    assert subprocess.run(command, timeout=60).returncode == 9
    return folder


@pytest.fixture
def revived(crashed, monkeypatch):
    window = MainWindow()
    window._disk_timer.stop()
    yield window
    monkeypatch.setattr(window._session, "confirm_leaving", lambda: True)
    window.close()


def test_recover_after_a_crash(revived, song, crashed, monkeypatch):
    content = song.read_bytes()
    asked = answer(monkeypatch, revived, Choice.RESTORE)
    revived.recover()
    assert len(asked) == 1 and revived._state.song["volume"] == 0.25
    assert revived._session.editor.dirty and song.read_bytes() == content
    # 復旧した内容を保存するまでは、控えも残す
    assert list(crashed.glob("*.recovery.json"))
    assert revived._session.save() and stored(song)["volume"] == 0.25
    assert not list(crashed.glob("*.recovery.json"))


def test_discard_the_backup(revived, song, crashed, monkeypatch):
    answer(monkeypatch, revived, Choice.DISCARD)
    assert revived.open(song)
    assert revived._state.song["volume"] != 0.25 and not list(crashed.glob("*.recovery.json"))


def test_postponed_backup_remains(revived, crashed, monkeypatch):
    answer(monkeypatch, revived, Choice.LATER)
    revived.recover()
    assert revived._session.path is None and list(crashed.glob("*.recovery.json"))


def test_recover_when_the_song_was_updated(revived, song, monkeypatch):
    """控えの後で曲が更新されていれば、どちらを残すかを尋ねる。"""
    change(song, lambda document: document.update(name="外部の名前"))
    answer(monkeypatch, revived, Choice.RESTORE, Choice.LOAD)
    revived.recover()
    assert revived._state.song["name"] == "外部の名前"
    revived._session.undo()
    assert revived._state.song["volume"] == 0.25


def test_broken_backup_is_set_aside(revived, crashed):
    file = next(crashed.glob("*.recovery.json"))
    file.write_text("{", encoding="utf-8")
    revived.recover()
    assert "壊れている" in revived._notice.text() and not file.exists()
    assert list(crashed.glob("*.broken"))


def test_backup_is_removed_after_saving(window, monkeypatch):
    monkeypatch.setattr(session_module, "BACKUP_DELAY", 0.01)
    folder = settings_folder() / "recovery"
    window._volume.setValue(0.5)
    wait(lambda: list(folder.glob("*.recovery.json")))
    window._session.undo()
    assert not list(folder.glob("*.recovery.json"))


# ---- 書き出し ----


def export(window, song, kind, path, **values):
    settings = window._settings
    dialog = ExportDialog(window, window._session.editor.content, song, settings)
    dialog.kind.setCurrentIndex(dialog.kind.findData(kind))
    for name, value in values.items():
        box = getattr(dialog, name)
        box.setCurrentIndex(box.findData(value))
    dialog.path.setText(str(path))
    dialog.run()
    return dialog


def test_export_matches_the_commands(window, song, tmp_path):
    """画面からの書き出しは、コマンドで書き出したファイルと同じ内容になる。"""
    for kind, command in (("wav", "render"), ("mid", "export-midi")):
        path, expected = tmp_path / f"gui.{kind}", tmp_path / f"cli.{kind}"
        # 拡張子がなければ付ける
        dialog = export(window, song, kind, path.with_suffix(""))
        wait(lambda dialog=dialog: not dialog._timer.isActive())
        assert "書き出しました" in dialog._message.text()
        arguments = [command, str(song), "--output", str(expected)]
        subprocess.run([sys.executable, "-m", "retro_music_master", *arguments], check=True)
        assert path.read_bytes() == expected.read_bytes()
    assert window._settings.export_folder == str(tmp_path)


def test_cancel_an_export(window, song, tmp_path):
    path = tmp_path / "canceled.wav"
    dialog = export(window, song, "wav", path)
    dialog.open()
    dialog.close()
    wait(lambda: not dialog._timer.isActive())
    assert dialog.exporter.canceled and "中止しました" in dialog._message.text()
    assert not path.exists() and not list(tmp_path.glob("*canceled*"))
    # 書き出しを止めた後は、もう一度で閉じる。残すと、後の試験で外部の更新を調べられない
    dialog.close()
    assert not dialog.isVisible()


def test_new_is_disabled_until_changed(unsaved, song):
    """始めたときのままなら、「新規」を押せない。変えるか、曲を開くと押せる。"""
    window, action = unsaved, unsaved.new_action
    assert not action.isEnabled()
    window.edit([{"op": "set", "path": "volume", "value": 0.7}])
    assert action.isEnabled()
    window.undo_action.trigger()
    assert not action.isEnabled() and window.redo_action.isEnabled()
    window.redo_action.trigger()
    window.undo_action.trigger()
    assert window.open(song) and action.isEnabled()
    action.trigger()
    assert window._session.path is None and not action.isEnabled()


def test_song_status_is_not_a_button(unsaved, song):
    """曲名には印を混ぜず、未保存の変更があるときだけ、横に色付きの文字で示す。"""
    window = unsaved
    assert window._name.text() == "新しい曲" and window._unsaved.text() == "まだ保存していない曲"
    change = [{"op": "set", "path": "volume", "value": 0.7}]
    window.edit(change)
    assert window._unsaved.text() == "● まだ保存していない曲"
    window.undo_action.trigger()
    assert window.open(song)
    assert window._name.text() == window._state.song["name"]
    assert not window._unsaved_mark.isVisible()
    window.edit(change)
    assert window._unsaved_mark.isVisible() and window._unsaved.text() == "● 未保存の変更あり"
    window.undo_action.trigger()
    assert not window._unsaved_mark.isVisible()


def test_accent_is_kept_in_the_background(application, monkeypatch):
    """暗い配色で前面にない窓の強調色が背景と同じ色になっても、前面にあるときの色で示す。"""
    groups, roles = QPalette.ColorGroup, QPalette.ColorRole
    shown = []

    class Application:
        @staticmethod
        def palette():
            palette = QPalette()
            for role in (roles.Accent, roles.Highlight):
                palette.setColor(groups.Active, role, QColor("#4cc2ff"))
                palette.setColor(groups.Inactive, role, QColor("#1e1e1e"))
            return palette

        setPalette = shown.append

    monkeypatch.setattr(theme, "QApplication", Application)
    monkeypatch.setattr(theme, "is_dark", lambda: True)
    theme.keep_accent()
    for role in (roles.Accent, roles.Highlight):
        assert shown[-1].color(groups.Inactive, role) == QColor("#4cc2ff")
    # 明るい配色では、標準の配色に戻すだけにする
    monkeypatch.setattr(theme, "is_dark", lambda: False)
    theme.keep_accent()
    assert len(shown) == 3 and shown[-1] == QPalette()


def test_theme(unsaved, monkeypatch):
    """配色を切り替え、次に開いたときも使う。"""
    # 試験用の画面では Qt の配色を変えられないため、選んだ配色だけを確かめる
    themes = ["light"]
    monkeypatch.setattr(main_window, "apply_theme", themes.append)
    monkeypatch.setattr(main_window, "is_dark", lambda: themes[-1] == "dark")
    for _ in range(2):
        unsaved.dark_action.trigger()
        assert unsaved.dark_action.isChecked() and not unsaved.light_action.isChecked()
    unsaved.close()
    themes.append("light")
    other = MainWindow()
    assert themes[-1] == "dark" and other.dark_action.isChecked()
    other.light_action.trigger()
    assert themes[-1] == "light" and other.light_action.isChecked()
    other.close()


def test_roll_follows_palette(unsaved):
    """配色が変わったら、操作しなくても、ピアノロールの各欄を新しい色で描き直す。"""
    roll = unsaved._roll
    parts = (roll.overview, roll.ruler, roll.notes, roll.changes)
    original = QApplication.palette()
    try:
        for base, text in (("#ffffff", "#000000"), ("#1e1e1e", "#ffffff"), ("#ffffff", "#000000")):
            palette = QPalette(original)
            palette.setColor(QPalette.ColorRole.Base, QColor(base))
            palette.setColor(QPalette.ColorRole.Text, QColor(text))
            QApplication.setPalette(palette)
            QApplication.processEvents()
            for part in parts:
                image = part.grab().toImage()
                color = image.pixelColor(image.width() - 12, image.height() - 5)
                # 影や目盛りが重なっても、背景の明暗は変わらない
                assert (color.lightness() > 127) == (base == "#ffffff"), type(part).__name__
    finally:
        QApplication.setPalette(original)


def test_compare_is_disabled_without_anything_to_compare(unsaved, song):
    """新しく作った曲や、変えていない曲では、編集前の曲を選べない。"""
    window, action = unsaved, unsaved.compare_action
    change = [{"op": "set", "path": "volume", "value": 0.7}]
    assert action.text() == "編集前の曲" and not action.isEnabled()
    window.edit(change)
    assert not action.isEnabled()
    window.undo_action.trigger()
    assert window.open(song) and not action.isEnabled()
    window.edit(change)
    assert action.isEnabled()
    window.undo_action.trigger()
    assert not action.isEnabled()


def test_undo_buttons_are_outside_the_menu(unsaved):
    bar = unsaved.findChild(QToolBar)
    for action, label in ((unsaved.undo_action, "↶ 元に戻す"), (unsaved.redo_action, "↷ やり直し")):
        assert not action.isEnabled() and not bar.widgetForAction(action).isEnabled()
        assert action.iconText() == label


def test_export_dialog_can_be_closed(window, song, tmp_path):
    """ボタン、Esc、窓の閉じるボタンのどれでも閉じる。書き出した後も同じ。"""
    ways = (
        lambda dialog: QTest.mouseClick(dialog.stop, LEFT),
        lambda dialog: QTest.keyClick(dialog, Qt.Key.Key_Escape),
        lambda dialog: dialog.close(),
    )
    for close in ways:
        for exported in (False, True):
            dialog = ExportDialog(window, window._session.editor.content, song, window._settings)
            dialog.open()
            if exported:
                dialog.kind.setCurrentIndex(dialog.kind.findData("mid"))
                dialog.path.setText(str(tmp_path / "closed.mid"))
                dialog._confirm = lambda _: True
                dialog.run()
                wait(lambda dialog=dialog: not dialog._timer.isActive())
            close(dialog)
            assert not dialog.isVisible()


def test_closing_while_exporting_cancels(window, song, tmp_path):
    """書き出している間は、閉じずに中止する。その後は閉じられる。"""
    dialog = ExportDialog(window, window._session.editor.content, song, window._settings)
    dialog.open()
    dialog.kind.setCurrentIndex(dialog.kind.findData("wav"))
    dialog.path.setText(str(tmp_path / "stopped.wav"))
    dialog.run()
    QTest.mouseClick(dialog.stop, LEFT)
    assert dialog.isVisible()
    wait(lambda: not dialog._timer.isActive())
    assert dialog.exporter.canceled and dialog.isVisible()
    QTest.mouseClick(dialog.stop, LEFT)
    assert not dialog.isVisible()


def test_export_confirms_overwriting(window, song, tmp_path, monkeypatch):
    path: Path = tmp_path / "kept.mid"
    path.write_bytes(b"kept")
    monkeypatch.setattr(ExportDialog, "_confirm", lambda *_: False)
    assert export(window, song, "mid", path).exporter is None
    assert path.read_bytes() == b"kept"


def test_preview_rate_follows_the_export(window, monkeypatch):
    def run(dialog):
        dialog._settings.export_rate = 22050

    monkeypatch.setattr(ExportDialog, "exec", run)
    window.seek(960)
    window.export()
    assert window._engine.sample_rate == 22050
    window._refresh_playback()
    assert abs(window._state.tick - 960) < 1


def test_file_dialogs_show_the_right_files(window, song, tmp_path, monkeypatch):
    """ファイルを選ぶ画面に、開けるファイルが表示される。"""
    patterns = []

    def choose(*arguments, **_):
        chosen = QFileDialog()
        chosen.setOption(QFileDialog.Option.DontUseNativeDialog)
        chosen.setNameFilter(arguments[3])
        # Qt が読み取った種類を、一覧の絞り込みと同じ方法で調べる
        patterns.append(chosen.findChild(QFileSystemModel).nameFilters())
        with untouched():
            delete(chosen)
        return "", ""

    for name in ("getOpenFileName", "getOpenFileNames", "getSaveFileName"):
        monkeypatch.setattr(FileDialog, name, choose)
    window.choose_song()
    window._tones._table.selectRow(0)
    window._tones.replace()
    window._tones.register_files = lambda _: None
    window._tones.register()
    dialog = ExportDialog(window, window._session.editor.content, song, window._settings)
    for kind in ("wav", "ogg", "mid"):
        dialog.kind.setCurrentIndex(dialog.kind.findData(kind))
        dialog._choose()
    tone, files = ["*.rtone.json"], [["*.wav"], ["*.ogg"], ["*.mid"]]
    assert patterns == [["*.rmm.json"], tone, tone, *files]


def test_presets_are_chosen_from_list(unsaved, monkeypatch):
    window, state = unsaved, unsaved._state
    heard = []
    monkeypatch.setattr(window, "_open_device", lambda: True)
    monkeypatch.setattr(window._engine, "preview", lambda tone: heard.append(tone.entry["id"]))
    menu = [action.text() for action in window._tones._add.menu().actions()]
    assert [text.partition("　")[0] for text in menu[:9]] == [
        "リード", "エコー", "パッド", "ベース", "ベル",
        "バスドラム", "スネア", "クローズハイハット", "オープンハイハット",
    ]  # fmt: skip
    assert menu[9:] == ["", "PSG・SSG", "OPN・OPM 風 FM", "PCM", "ファイルから選ぶ…"]

    popup = window._tones.open_presets("FM")
    table = popup._table
    row = next(i for i in range(table.rowCount()) if table.item(i, 1).text() == "049 ストリングス")
    # 試聴だけでは登録しない
    table.cellWidget(row, 0).pressed.emit()
    assert heard == ["strings"] and len(state.song["tones"]) == 1
    table.scrollToItem(table.item(row, 1))
    QTest.mouseClick(table.viewport(), LEFT, NONE, table.visualItemRect(table.item(row, 1)).center())
    assert not popup.isVisible() and "strings" in state.content.tones

    titles = window._tones.open_presets("PCM")._table
    assert titles.rowCount() == 144 and titles.item(0, 1).text() == "001 ピアノ"
    assert titles.item(143, 1).text() == "144 タンバリン"

    # 同じ音色は 2 つ登録しない。キーでも選べる
    popup = window._tones.open_presets("FM")
    popup._table.selectRow(row)
    QTest.keyClick(popup._table, Qt.Key.Key_Return)
    assert len(state.song["tones"]) == 2 and "登録済み" in window._notice.text()
    window._session.undo()
    assert len(state.song["tones"]) == 1
