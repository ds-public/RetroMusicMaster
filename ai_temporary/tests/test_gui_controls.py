"""矢印キー、Ctrl＋クリック、テンポの欄による操作を、画面を出さずに確かめる。"""

import os

import pytest
from gui_helpers import LEFT, NONE, RIGHT

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QCursor, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_gui_editing import CONTROL, drag, spot

from retro_music_master.gui import main_window, ruler

UP, DOWN = Qt.Key.Key_Up, Qt.Key.Key_Down
BACK, FORWARD = Qt.Key.Key_Left, Qt.Key.Key_Right


@pytest.fixture
def point(monkeypatch):
    """マウスを、部品の中央に重ねたことにする。"""
    place = QPoint(-1000, -1000)

    class Cursor(QCursor):
        @staticmethod
        def pos():
            return place

    def move(widget):
        nonlocal place
        place = widget.mapToGlobal(widget.rect().center())

    monkeypatch.setattr(main_window, "QCursor", Cursor)
    return move


def hold(window, key):
    """押し続けている間に届くキーを送る。"""
    for kind in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
        QApplication.sendEvent(window, QKeyEvent(kind, key, NONE, "", True))


def turn(widget, amount):
    """窓を通して、部品の中央でホイールを回す。"""
    window = widget.window()
    place = QPointF(widget.mapTo(window, widget.rect().center()))
    QTest.wheelEvent(window.windowHandle(), place, QPoint(0, amount))


# ---- 音符 ----


def test_control_click_selects_several_notes(window):
    state, notes = window._state, window._roll.notes
    first, second, third = state.track["notes"][:3]
    before = state.song

    def click(note, modifiers=CONTROL):
        place = spot(window, note["start"] + note["length"] / 3, note["pitch"])
        QTest.mouseClick(notes, LEFT, modifiers, place)

    click(first, NONE)
    click(second)
    click(third)
    assert state.selected == {first["id"], second["id"], third["id"]}
    # もう一度で外れ、空いた場所では選択を保つ
    click(second)
    assert state.selected == {first["id"], third["id"]}
    QTest.mouseClick(notes, LEFT, CONTROL, spot(window, first["start"] + 5, first["pitch"] + 9))
    assert state.selected == {first["id"], third["id"]}
    assert state.song is before
    # 範囲選択と同じように、まとめて動かせる
    QTest.keyClick(window, UP)
    assert [note["pitch"] for note in state.selected_notes()] == [
        first["pitch"] + 1, third["pitch"] + 1,
    ]  # fmt: skip


def test_control_drag_still_copies(window):
    """選んでいない音符の Ctrl＋ドラッグでは、その音符だけを複製する。"""
    state = window._state
    first, second = state.track["notes"][:2]
    count = len(state.track["notes"])
    state.apply([{"op": "set", "path": f"{state.track_id}.mode", "value": "poly"}])
    state.select({first["id"]})
    start = spot(window, second["start"] + second["length"] / 3, second["pitch"])
    drag(window._roll.notes, start, start - QPoint(0, round(window._roll.view.key_height * 9)), CONTROL)
    assert len(state.track["notes"]) == count + 1
    assert [note["pitch"] for note in state.selected_notes()] == [second["pitch"] + 9]


# ---- タイムラインの矢印キー ----


@pytest.mark.parametrize("part", ["notes", "ruler", "keys", "changes"])
def test_octave_keys(window, point, part):
    state, view = window._state, window._roll.view
    point(getattr(window._roll, part))
    before = state.song
    view.move(row=20)
    assert view.maximum_row > 32
    QTest.keyClick(window, DOWN)
    assert view.row == 32
    QTest.keyClick(window, UP)
    QTest.keyClick(window, UP)
    assert view.row == 8
    # 端で止まり、押し続けても移らない。押し直すと反対の端へ移る
    QTest.keyClick(window, UP)
    assert view.row == 0
    hold(window, UP)
    assert view.row == 0
    QTest.keyClick(window, UP)
    assert view.row == view.maximum_row
    hold(window, DOWN)
    assert view.row == view.maximum_row
    QTest.keyClick(window, DOWN)
    assert view.row == 0 and state.song is before


def test_bar_keys(window, point):
    state, view = window._state, window._roll.view
    point(window._roll.notes)
    bar = state.meters.bar_start(2)
    view.zoom_bars(4, 0)
    view.move(tick=0)
    assert view.maximum_tick > bar * 2
    QTest.keyClick(window, FORWARD)
    assert view.tick == bar
    view.move(tick=bar * 1.5)
    QTest.keyClick(window, BACK)
    assert view.tick == bar
    QTest.keyClick(window, BACK)
    assert view.tick == 0
    hold(window, BACK)
    assert view.tick == 0
    QTest.keyClick(window, BACK)
    assert view.tick == view.maximum_tick
    hold(window, FORWARD)
    assert view.tick == view.maximum_tick
    QTest.keyClick(window, FORWARD)
    assert view.tick == 0
    # 動かせる幅がなければ、何もしない
    view._axes.scale = view._axes.size[0] / (state.end * 5)
    view.move(tick=0)
    assert view.maximum_tick == 0
    for key in (FORWARD, BACK):
        QTest.keyClick(window, key)
        assert view.tick == 0


def test_arrow_keys_move_selected_notes(window, point):
    """音符を選んでいる間は、タイムラインの上でも音符を動かす。入力欄の中では欄の操作とする。"""
    state, view = window._state, window._roll.view
    point(window._roll.notes)
    note = state.track["notes"][0]
    state.select({note["id"]})
    row = view.row
    QTest.keyClick(window, UP)
    assert state.note["pitch"] == note["pitch"] + 1 and view.row == row
    box = window._values.velocity
    box.setFocus()
    velocity = box.value()
    QTest.keyClick(box, UP)
    assert box.value() == velocity + 1 and view.row == row
    # タイムラインの外では、何も動かさない
    window._roll.notes.setFocus()
    state.select(())
    point(window._values)
    QTest.keyClick(window, UP)
    assert view.row == row


# ---- 一覧の矢印キー ----


def test_track_keys(window, point):
    state = window._state
    names = [track["id"] for track in state.song["tracks"]]
    assert len(names) > 1
    point(window._tracks._table)
    state.select_track(names[0])
    # 音符を選んでいても、一覧の上ではトラックを移す
    state.select({state.track["notes"][0]["id"]})
    before = state.song
    for name in (*names[1:], names[0]):
        QTest.keyClick(window, DOWN)
        assert state.track_id == name and window._tracks._table.currentRow() == names.index(name)
    QTest.keyClick(window, UP)
    assert state.track_id == names[-1] and state.song is before
    state.apply([{"op": "remove_track", "id": name} for name in names[1:]])
    row = window._roll.view.row
    QTest.keyClick(window, DOWN)
    assert state.track_id == names[0] and window._roll.view.row == row


def test_tone_keys_and_new_track(window, point):
    state, table = window._state, window._tones._table
    tones = [tone["id"] for tone in state.song["tones"]]
    assert len(tones) > 1
    # 音色を選んでいなければ、これまでどおり先頭の音色にする
    assert window._tones.current is None
    window._tracks.add("tone")
    assert state.track["tone"] == tones[0]
    point(table)
    for name in (*tones, tones[0]):
        QTest.keyClick(window, DOWN)
        assert window._tones.current == name
    QTest.keyClick(window, UP)
    assert window._tones.current == tones[-1]
    window._tracks.add("tone")
    assert state.track["tone"] == tones[-1]
    # 加えた後も、音色の選択は変わらない
    assert window._tones.current == tones[-1]


# ---- テンポ ----


def test_tempo_box(window):
    state, corner = window._state, window._roll.corner
    box = corner.tempo
    tempos = [{"start": 0, "bpm": 120.5}, {"start": 3840, "bpm": 90}]
    state.apply([{"op": "set", "path": "tempos", "value": tempos}])
    window.seek(480)
    assert box.value.text() == "120.5"
    before, steps = state.song, len(window._session.editor._undo)

    # 続けて変えた分は、1 回の編集にまとめる。再生位置は動かない
    QTest.mouseClick(box.plus, LEFT)
    turn(box.value, 240)
    turn(box.value, -60)
    turn(box.value, -60)
    QTest.mouseClick(box.value, LEFT)
    assert box.value.text() == "122.5" and state.song is before and state.tick == 480
    box.flush()
    assert state.song["tempos"] == [{"start": 0, "bpm": 122.5}, tempos[1]]
    assert len(window._session.editor._undo) == steps + 1

    # 再生位置のテンポを変える
    window.seek(3840)
    assert box.value.text() == "90"
    QTest.mouseClick(box.minus, LEFT)
    QTest.qWait(400)
    assert [item["bpm"] for item in state.song["tempos"]] == [122.5, 89]
    # 保存や元に戻すのキーでは、先に確定する
    QTest.mouseClick(box.minus, LEFT)
    QTest.keyClick(window, Qt.Key.Key_Z, CONTROL)
    assert [item["bpm"] for item in state.song["tempos"]] == [122.5, 89]
    assert box.value.text() == "89"
    # 次のテンポへ進むと、変えていた方を確定する
    QTest.mouseClick(box.minus, LEFT)
    window.seek(0)
    assert [item["bpm"] for item in state.song["tempos"]] == [122.5, 88]
    assert box.value.text() == "122.5"


def test_double_click_on_the_tempo_opens_the_dialog(window, monkeypatch):
    """再生位置で使っているテンポを、数値で変える。目盛りには、途中の変更だけを示す。"""
    state, roll = window._state, window._roll
    box, asked = roll.corner.tempo, []
    answers = iter((95.125, None))

    def ask(_parent, place, value):
        asked.append((place, value))
        return next(answers)

    monkeypatch.setattr(ruler, "ask_tempo", ask)
    tempos = [{"start": 0, "bpm": 120}, {"start": 3840, "bpm": 90}]
    state.apply([{"op": "set", "path": "tempos", "value": tempos}])
    roll.view.move(tick=0)
    roll.ruler.grab()
    assert [mark.tick for mark in roll.ruler._marks if mark.kind == "tempos"] == [3840]
    assert any(mark.kind == "meters" and mark.tick == 0 for mark in roll.ruler._marks)

    window.seek(3840)
    QTest.mouseDClick(box.value, LEFT)
    assert asked == [(state.meters.text(3840), 90)] and state.tick == 3840
    assert [item["bpm"] for item in state.song["tempos"]] == [120, 95.125]
    # 取り消すと変えない。ボタンのすばやい 2 回押しでは開かない
    before = state.song
    QTest.mouseDClick(box.value, LEFT)
    assert state.song is before and len(asked) == 2
    QTest.mouseClick(box.plus, LEFT)
    QTest.mouseDClick(box.plus, LEFT)
    box.flush()
    assert len(asked) == 2 and state.song["tempos"][1]["bpm"] > 96


def test_control_right_drag_scrolls(window):
    """つかんだ場所がマウスに付いてくる。選択と曲は変えず、動かさなければメニューを出す。"""
    state, view, notes = window._state, window._roll.view, window._roll.notes
    view.zoom_bars(4, 0)
    view.move(tick=1920, row=30)
    note = state.track["notes"][0]
    state.select({note["id"]})
    before = state.song
    start = QPoint(200, 150)
    tick, scale, height = view.tick, view.scale, view.key_height
    drag(notes, start, start + QPoint(-60, 48), CONTROL, RIGHT)
    assert view.tick == pytest.approx(tick + 60 / scale)
    assert view.row == pytest.approx(30 - 48 / height)
    assert (view.scale, view.key_height) == (scale, height)
    assert state.song is before and state.selected == {note["id"]}
    assert QApplication.activePopupWidget() is None and notes._drag is None
    # 端で止まる
    drag(notes, start, start + QPoint(3000, 3000), CONTROL, RIGHT)
    assert (view.tick, view.row) == (0, 0)
    # Ctrl を押さない右ドラッグは、範囲選択のまま
    drag(notes, start, start + QPoint(60, 60), button=RIGHT)
    assert (view.tick, view.row) == (0, 0)
    QTest.mouseClick(notes, RIGHT, CONTROL, start)
    menu = QApplication.activePopupWidget()
    assert menu is not None
    menu.close()


def test_tempo_box_limits(window):
    state, box = window._state, window._roll.corner.tempo
    turn(box, 120 * 1000)
    box.flush()
    assert state.song["tempos"][0]["bpm"] == 400 and not box.plus.isEnabled()
    turn(box, -120 * 1000)
    box.flush()
    assert state.song["tempos"][0]["bpm"] == 20 and not box.minus.isEnabled()
    # 遅くして曲の長さの上限を超える場合は、理由を示して元の値に戻す
    state.apply([
        {"op": "set", "path": "tempos", "value": [{"start": 0, "bpm": 120}]},
        {"op": "set", "path": "length", "value": 1920 * 30},
        {"op": "set", "path": "maximum_minutes", "value": 1},
    ])  # fmt: skip
    before = state.song
    turn(box, -120)
    box.flush()
    assert state.song is before and box.value.text() == "120"
    assert "最大時間" in window._notice.text()


def test_tempo_box_does_not_overlap_the_start_area(window):
    corner = window._roll.corner
    box = corner.tempo
    assert corner.rect().contains(box.geometry()) and box.y() >= 20
    for part in (box.minus, box.value, box.plus):
        assert box.rect().contains(part.geometry()) and part.width() >= 18
    window.seek(960)
    QTest.mouseClick(corner, LEFT, NONE, QPoint(corner.width() // 2, box.y() // 2))
    assert window._state.tick == 0
