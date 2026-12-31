"""小節単位の編集、マウスの位置への貼り付け、選択の解除を、画面を出さずに確かめる。"""

import os

import pytest
from gui_helpers import LEFT, NONE, RIGHT, wait

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QContextMenuEvent, QCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu
from test_gui_editing import CONTROL, drag, spot

from retro_music_master.gui import main_window, ruler

BAR = 1920


@pytest.fixture
def point(monkeypatch):
    """マウスを、部品の中の位置に置いたことにする。"""
    place = QPoint(-1000, -1000)

    class Cursor(QCursor):
        @staticmethod
        def pos():
            return place

    def move(widget, position):
        nonlocal place
        place = widget.mapToGlobal(position)

    monkeypatch.setattr(main_window, "QCursor", Cursor)
    return move


@pytest.fixture
def bars(window):
    """音符を、確かめやすい並びに置き換えた画面を返す。4/4 で、1 小節は 1920 tick とする。"""
    state = window._state
    operations = [
        {"op": "remove_notes", "ids": [n["id"] for n in track["notes"]]}
        for track in state.song["tracks"]
        if track["notes"]
    ]
    first, second = [t["id"] for t in state.song["tracks"] if t["type"] == "tone"][:2]
    operations += [
        {"op": "set", "path": "loop_start", "value": None},
        {"op": "set", "path": "length", "value": None},
        {"op": "set", "path": "meters", "value": [{"start": 0, "beats": 4, "unit": 4}]},
        *(
            {"op": "set", "path": f"{name}.{curve}", "value": []}
            for name in (first, second)
            for curve in ("volume_curve", "pitch_curve")
        ),
        {"op": "add_notes", "track": first, "notes": [
            {"start": 0, "length": 480, "pitch": 60}, {"start": BAR + 240, "length": 480, "pitch": 62},
            {"start": BAR * 7, "length": 480, "pitch": 64},
        ]},
        {"op": "add_notes", "track": second, "notes": [{"start": 480, "length": 240, "pitch": 50}]},
    ]  # fmt: skip
    assert state.apply(operations)
    window._roll.view.fit()
    window.names = first, second
    return window


def notes(window, number=0):
    track = next(t for t in window._state.song["tracks"] if t["id"] == window.names[number])
    return [(n["start"], n["length"], n["pitch"]) for n in track["notes"]]


def curve(window, number=0, name="volume_curve"):
    return next(t for t in window._state.song["tracks"] if t["id"] == window.names[number])[name]


def at(window, bar, share=0.5):
    """小節の中の位置に当たる、目盛りの上の点を返す。"""
    return QPoint(round(window._roll.view.x((bar - 1 + share) * BAR)), 8)


def menu_of(widget, place):
    """小節を選んでいる間の、右クリックのメニューを返す。"""
    if widget.contextMenuPolicy() == Qt.ContextMenuPolicy.PreventContextMenu:
        QTest.mouseClick(widget, RIGHT, NONE, place)
    else:
        reason = QContextMenuEvent.Reason.Mouse
        event = QContextMenuEvent(reason, place, widget.mapToGlobal(place))
        QApplication.sendEvent(widget, event)
    (menu,) = widget.findChildren(QMenu)
    return menu, {item.text(): item for item in menu.actions() if item.text()}


def close(menu):
    menu.close()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


# ---- 音符 ----


def test_paste_notes_at_the_pointer(bars, point):
    state, view = bars._state, bars._roll.notes
    state.select([state.track["notes"][0]["id"]])
    QTest.keyClick(bars, Qt.Key.Key_C, CONTROL)
    point(view, spot(bars, BAR * 3 + 130, 70))
    QTest.keyClick(bars, Qt.Key.Key_V, CONTROL)
    unit = state.snap
    assert (state.note["pitch"], state.note["start"] % unit) == (70, 0)
    assert abs(state.note["start"] - BAR * 3 - 130) <= unit
    # 目盛りの上では、元の高さのまま貼り付ける
    point(bars._roll.ruler, at(bars, 6))
    QTest.keyClick(bars, Qt.Key.Key_V, CONTROL)
    assert state.note["pitch"] == 60 and state.meters.locate(state.note["start"])[0] == 6
    # タイムラインの外とメニューでは、再生位置に貼り付ける
    point(bars._tracks, QPoint(5, 5))
    for number, tick in enumerate((BAR * 4, BAR * 2)):
        bars.seek(tick)
        if number:
            bars._paste_at_playhead()
        else:
            QTest.keyClick(bars, Qt.Key.Key_V, CONTROL)
        assert state.note["start"] == tick and state.note["pitch"] == 60


def test_escape_clears_the_selection_first(bars, monkeypatch):
    state = bars._state
    state.set_span((0, BAR))
    state.select([n["id"] for n in state.track["notes"]])
    QTest.keyClick(bars, Qt.Key.Key_Escape)
    assert not state.selected and state.span == (0, BAR)
    state.set_bars((1, 2))
    QTest.keyClick(bars, Qt.Key.Key_Escape)
    assert state.bars is None and state.span == (0, BAR)
    QTest.keyClick(bars, Qt.Key.Key_Escape)
    assert state.span is None


# ---- 小節の選択 ----


def test_long_press_selects_a_bar(bars):
    state, target = bars._state, bars._roll.ruler
    assert target._hold.interval() == ruler._HOLD_TIME == 750
    target._hold.setInterval(20)
    bars.seek(480)
    state.select([state.track["notes"][0]["id"]])
    QTest.mousePress(target, LEFT, NONE, at(bars, 3))
    wait(lambda: state.bars)
    assert state.bars == (3, 3) and not state.selected
    # 押したまま動かすと広がり、離しても再生位置は動かない
    QTest.mouseMove(target, at(bars, 5))
    QTest.mouseRelease(target, LEFT, NONE, at(bars, 5))
    assert state.bars == (3, 5) and state.tick == 480 and state.span is None
    # 範囲の外の左クリックで解除し、再生位置は動かさない
    QTest.mouseClick(target, LEFT, NONE, at(bars, 7))
    assert state.bars is None and state.tick == 480
    # 短いクリックとドラッグは、これまでどおり
    target._hold.setInterval(750)
    QTest.mouseClick(target, LEFT, NONE, at(bars, 7))
    assert state.bars is None and state.tick > BAR * 5
    drag(target, at(bars, 2, 0), at(bars, 4, 0))
    assert state.span == (BAR, BAR * 3) and not target._hold.isActive()


@pytest.mark.parametrize("part", ["ruler", "notes", "changes"])
def test_sliders_change_the_range(bars, part):
    state, target = bars._state, getattr(bars._roll, part)
    state.set_bars((3, 4))
    drag(target, at(bars, 5, 0) - QPoint(2, 0), at(bars, 6, 0.9))
    assert state.bars == (3, 6)
    drag(target, at(bars, 3, 0) + QPoint(2, 0), at(bars, 2, 0.1))
    assert state.bars == (2, 6)
    # 反対の端は越えない
    drag(target, at(bars, 2, 0) + QPoint(2, 0), at(bars, 8))
    assert state.bars == (6, 6)
    assert not bars.grab().isNull()


def test_ruler_menu_selects_the_pointed_bar(bars):
    state = bars._state
    menu, _ = menu_of(bars._roll.ruler, at(bars, 3, 0.97))
    actions = menu.actions()
    assert [item.text() for item in actions[-2:]] == ["", "この小節を選択"]
    actions[-1].trigger()
    close(menu)
    assert state.bars == (3, 3)


def test_right_long_press_selects_bars(bars):
    state, target = bars._state, bars._roll.ruler
    target._hold.setInterval(20)
    tick, before = state.tick, bars._roll.view.tick
    QTest.mousePress(target, RIGHT, NONE, at(bars, 3))
    wait(lambda: state.bars)
    assert state.bars == (3, 3)
    # 押したまま動かすと広がり、表示は動かない。離してもメニューは出さない
    QTest.mouseMove(target, at(bars, 5))
    QTest.mouseRelease(target, RIGHT, NONE, at(bars, 5))
    assert state.bars == (3, 5) and (state.tick, bars._roll.view.tick) == (tick, before)
    assert not target.findChildren(QMenu)
    # 離した後は、マウスを動かしても範囲は変わらない
    QTest.mouseMove(target, at(bars, 7))
    assert state.bars == (3, 5)


@pytest.mark.parametrize("selected", [None, (2, 3)])
def test_right_drag_scrolls_the_ruler(bars, selected):
    state, view, target = bars._state, bars._roll.view, bars._roll.ruler
    view.zoom_bars(3, 0)
    view.move(tick=BAR * 2)
    state.set_bars(selected)
    song, tick, start = state.song, state.tick, QPoint(200, 8)
    grabbed = view.tick_at(200)
    QTest.mousePress(target, RIGHT, NONE, start)
    assert target._hold.isActive() == (selected is None)
    QTest.mouseMove(target, start - QPoint(60, 0))
    assert target.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    assert abs(view.tick_at(140) - grabbed) < 1 and view.tick > BAR * 2
    assert not target._hold.isActive()
    # 端では止まり、元の位置に戻して離しても、メニューは出ない
    QTest.mouseMove(target, start + QPoint(5000, 0))
    assert view.tick == 0
    QTest.mouseMove(target, start)
    assert abs(view.tick - BAR * 2) < 1
    # もう一方のボタンは受け付けない
    QTest.mousePress(target, LEFT, NONE, start)
    QTest.mouseRelease(target, LEFT, NONE, start)
    assert target._grab
    QTest.mouseRelease(target, RIGHT, NONE, start)
    assert target.cursor().shape() == Qt.CursorShape.ArrowCursor
    assert not target.findChildren(QMenu)
    assert (state.bars, state.span, state.tick) == (selected, None, tick) and state.song is song


def test_right_drag_without_room_and_cancel(bars):
    view, target = bars._roll.view, bars._roll.ruler
    # 曲がすべて収まり、左右に動かせない幅まで縮める
    view.restore((0, view.scale / 8, *view.place[2:]))
    assert view.maximum_tick == 0
    for escape in (False, True):
        QTest.mousePress(target, RIGHT, NONE, QPoint(200, 8))
        QTest.mouseMove(target, QPoint(100, 8))
        assert view.tick == 0 and not target._hold.isActive()
        if escape:
            assert target.cancel()
            assert target.cursor().shape() == Qt.CursorShape.ArrowCursor
        QTest.mouseRelease(target, RIGHT, NONE, QPoint(100, 8))
        assert not target.findChildren(QMenu) and bars._state.bars is None


def test_notes_cannot_be_edited_while_bars_are_selected(bars):
    state, view = bars._state, bars._roll.notes
    before = state.song
    state.set_bars((1, 1))
    QTest.keyClick(bars, Qt.Key.Key_A, CONTROL)
    drag(view, spot(bars, 100, 60), spot(bars, 200, 60) + QPoint(3, 0), button=RIGHT)
    QTest.mouseClick(view, LEFT, NONE, spot(bars, 900, 60))
    QTest.mouseDClick(bars._roll.changes, LEFT, NONE, spot(bars, 900, 119))
    QTest.mouseRelease(bars._roll.changes, LEFT, NONE, spot(bars, 900, 119))
    assert state.song is before and not state.selected and state.bars == (1, 1)


# ---- 小節の編集 ----


@pytest.mark.parametrize("part", ["ruler", "notes", "changes"])
def test_drag_moves_and_copies_bars(bars, part):
    state, target = bars._state, getattr(bars._roll, part)
    before, names = state.song, [n["id"] for n in state.track["notes"]]
    state.set_bars((1, 2))
    drag(target, at(bars, 1), at(bars, 4))
    assert state.bars == (4, 5)
    assert notes(bars)[:2] == [(BAR * 3, 480, 60), (BAR * 4 + 240, 480, 62)]
    assert notes(bars, 1) == [(BAR * 3 + 480, 240, 50)]
    # 動かした音符の ID は変わらず、1 回で元に戻る
    assert [n["id"] for n in state.track["notes"]] == names
    bars._session.undo()
    assert state.song["tracks"] == before["tracks"]
    state.set_bars((1, 1))
    drag(target, at(bars, 1), at(bars, 8), CONTROL)
    assert state.bars == (8, 8)
    # 複製先の音符は置き換わる
    assert notes(bars) == [(0, 480, 60), (BAR + 240, 480, 62), (BAR * 7, 480, 60)]
    assert notes(bars, 1) == [(480, 240, 50), (BAR * 7 + 480, 240, 50)]


def test_overlapping_move_and_cancel(bars):
    state, target = bars._state, bars._roll.ruler
    before = state.song
    state.set_bars((1, 2))
    QTest.mousePress(target, LEFT, NONE, at(bars, 1))
    QTest.mouseMove(target, at(bars, 3))
    assert not bars.grab().isNull()
    QTest.keyClick(bars, Qt.Key.Key_Escape)
    QTest.mouseRelease(target, LEFT, NONE, at(bars, 3))
    assert state.song is before and state.bars == (1, 2)
    drag(target, at(bars, 1), at(bars, 2))
    assert notes(bars)[:2] == [(BAR, 480, 60), (BAR * 2 + 240, 480, 62)]


@pytest.mark.parametrize("part", ["ruler", "notes", "changes"])
def test_bar_menus(bars, part):
    state, target = bars._state, getattr(bars._roll, part)
    state.set_bars((1, 1))
    menu, items = menu_of(target, at(bars, 5))
    assert list(items) == ["貼り付け"] and not items["貼り付け"].isEnabled()
    close(menu)
    menu, items = menu_of(target, at(bars, 1))
    assert list(items) == ["コピー", "複製", "切り取り"]
    items["コピー"].trigger()
    close(menu)
    menu, items = menu_of(target, at(bars, 5))
    items["貼り付け"].trigger()
    close(menu)
    assert state.bars == (5, 5) and (BAR * 4, 480, 60) in notes(bars)
    state.set_bars((2, 2))
    menu, items = menu_of(target, at(bars, 2))
    items["切り取り"].trigger()
    close(menu)
    # 切り取っても、後ろの小節は動かない。切り取った内容は、貼り付けられる
    assert [note[0] for note in notes(bars)] == [0, BAR * 4, BAR * 7]
    menu, items = menu_of(target, at(bars, 6))
    items["貼り付け"].trigger()
    close(menu)
    assert (BAR * 5 + 240, 480, 62) in notes(bars)


def test_delete_key_keeps_the_copied_content(bars, point):
    """Delete は、切り取りと違い、コピーした内容を変えない。"""
    state, target = bars._state, bars._roll.ruler
    first, second = state.track["notes"][:2]
    state.select([first["id"]])
    QTest.keyClick(bars, Qt.Key.Key_C, CONTROL)
    state.select([second["id"]])
    QTest.keyClick(bars, Qt.Key.Key_Delete)
    assert second not in state.track["notes"]
    point(target, at(bars, 5, 0.01))
    QTest.keyClick(bars, Qt.Key.Key_V, CONTROL)
    assert state.note["pitch"] == first["pitch"] == 60
    state.set_bars((1, 1))
    QTest.keyClick(bars, Qt.Key.Key_C, CONTROL)
    state.set_bars((8, 8))
    QTest.keyClick(bars, Qt.Key.Key_Delete)
    assert BAR * 7 not in [note[0] for note in notes(bars)]
    point(target, at(bars, 3))
    QTest.keyClick(bars, Qt.Key.Key_V, CONTROL)
    assert (BAR * 2, 480, 60) in notes(bars)


def test_refused_cut_keeps_the_copied_bars(bars):
    """ループ開始点より後の音符がなくなる切り取りは断り、前にコピーした内容を残す。"""
    state, actions = bars._state, bars._roll.bars
    state.apply([{"op": "set", "path": "loop_start", "value": BAR * 6}])
    state.set_bars((1, 1))
    actions.copy()
    before = state.song
    state.set_bars((8, 8))
    actions.cut()
    assert state.song is before and "ループ開始点" in bars._notice.text()
    actions.paste(3)
    assert (BAR * 2, 480, 60) in notes(bars)


def test_duplicate_from_the_menu(bars):
    """選んだ小節を、すぐ後ろに上書きで複製する。置けない場合は、貼り付けと同じ理由を示す。"""
    state, target = bars._state, bars._roll.ruler

    def duplicate(place):
        menu, items = menu_of(target, place)
        items["複製"].trigger()
        close(menu)

    state.set_bars((1, 2))
    duplicate(at(bars, 2))
    expected = [(0, 480, 60), (BAR + 240, 480, 62), (BAR * 2, 480, 60), (BAR * 3 + 240, 480, 62)]
    assert notes(bars)[:4] == expected and state.bars == (3, 4)
    assert not bars._roll.bars.can_paste
    # 続けて選ぶと、さらに後ろへ並ぶ
    duplicate(at(bars, 3))
    assert state.bars == (5, 6) and (BAR * 4, 480, 60) in notes(bars)
    meters = [{"start": 0, "beats": 4, "unit": 4}, {"start": BAR * 6, "beats": 3, "unit": 4}]
    state.apply([{"op": "set", "path": "meters", "value": meters}])
    before = state.song
    duplicate(at(bars, 5))
    assert state.song is before and state.bars == (5, 6) and "拍子が違う" in bars._notice.text()


def test_bar_keys(bars, point):
    state, target = bars._state, bars._roll.ruler
    before = state.song
    state.set_bars((1, 1))
    point(target, at(bars, 4))
    QTest.keyClick(bars, Qt.Key.Key_V, CONTROL)
    assert state.song is before
    QTest.keyClick(bars, Qt.Key.Key_C, CONTROL)
    # 選択中の範囲の上には貼り付けない
    point(target, at(bars, 1))
    QTest.keyClick(bars, Qt.Key.Key_V, CONTROL)
    assert state.song is before and "範囲の外" in bars._notice.text()
    point(target, at(bars, 4))
    QTest.keyClick(bars, Qt.Key.Key_V, CONTROL)
    assert state.bars == (4, 4) and (BAR * 3, 480, 60) in notes(bars)
    QTest.keyClick(bars, Qt.Key.Key_D, CONTROL)
    assert state.bars == (5, 5) and (BAR * 4, 480, 60) in notes(bars)
    QTest.keyClick(bars, Qt.Key.Key_Delete)
    assert (BAR * 4, 480, 60) not in notes(bars) and state.bars == (5, 5)
    # 空の小節を貼り付けると、貼り付け先も空になる
    QTest.keyClick(bars, Qt.Key.Key_X, CONTROL)
    point(target, at(bars, 1))
    QTest.keyClick(bars, Qt.Key.Key_V, CONTROL)
    assert notes(bars)[0][0] == BAR + 240


def test_notes_across_the_bar_line(bars):
    """境目で重なる場合だけ、前の音符を短くする。"""
    state, name = bars._state, bars.names[0]
    state.apply([{"op": "add_notes", "track": name, "notes": [
        {"start": BAR * 3 + 960, "length": 1440, "pitch": 70},
        {"start": BAR * 5, "length": 480, "pitch": 70},
    ]}])  # fmt: skip
    # 後ろの小節の音符と重なる
    state.set_bars((4, 4))
    bars._roll.bars.copy_to(5)
    assert (BAR * 4 + 960, 960, 70) in notes(bars) and (BAR * 5, 480, 70) in notes(bars)
    bars._session.undo()
    # 前の小節から延びている音符と重なる
    state.set_bars((6, 6))
    bars._roll.bars.move(5)
    assert (BAR * 3 + 960, 960, 70) in notes(bars) and (BAR * 4, 480, 70) in notes(bars)


def test_different_meters_and_the_end(bars):
    state = bars._state
    meters = [{"start": 0, "beats": 4, "unit": 4}, {"start": BAR * 4, "beats": 3, "unit": 4}]
    state.apply([{"op": "set", "path": "meters", "value": meters}])
    before = state.song
    state.set_bars((1, 1))
    assert bars._roll.bars.fits(4) and not bars._roll.bars.fits(5)
    assert not bars._roll.bars.move(5)
    assert state.song is before and "拍子が違う" in bars._notice.text() and state.bars == (1, 1)
    bars._session.undo()
    # 曲末を指定した曲では、貼り付けた小節の終わりまで延ばす
    state.apply([{"op": "set", "path": "length", "value": BAR * 8}])
    state.set_bars((1, 1))
    assert bars._roll.bars.copy_to(10)
    assert state.song["length"] == BAR * 10


def test_curves_follow_the_bars(bars):
    state, name = bars._state, bars.names[0]
    path = f"{name}.volume_curve"
    points = [[0, 0.8, "step"], [BAR, 0.2, "linear"], [BAR * 2 - 1, 0.6, "step"], [BAR * 2, 0.8, "step"]]
    state.apply([{"op": "set", "path": path, "value": points}])

    def value(tick):
        from retro_music_master.song.curve import value_at

        return round(value_at(curve(bars), tick, 1), 3)

    state.set_bars((2, 2))
    assert bars._roll.bars.move(4)
    assert (value(BAR * 3), value(BAR * 4 - 1)) == (0.2, 0.6)
    # 元の場所と、範囲の外は、前後と同じ値になる
    assert {value(tick) for tick in (0, BAR, BAR * 2, BAR * 3 - 1, BAR * 4, BAR * 7)} == {0.8}
    assert not curve(bars, 1) and not curve(bars, 0, "pitch_curve")
    bars._roll.bars.delete()
    assert {value(tick) for tick in range(0, BAR * 8, 240)} == {0.8}
    # 同じ値の小節を複製しても、点を増やさない
    before = curve(bars)
    state.set_bars((6, 6))
    bars._roll.bars.copy_to(7)
    assert curve(bars) == before


def test_bars_are_not_pasted_into_another_song(bars):
    state, tabs = bars._state, bars._tabs
    state.set_bars((1, 1))
    bars._roll.bars.copy()
    tabs.create()
    assert state.bars is None and not bars._roll.bars.can_paste
    state.set_bars((1, 1))
    assert not bars._roll.bars.paste(3)
    tabs.step(-1)
    assert state.bars is None and bars._roll.bars.can_paste
