"""音色とドラムのトラックを、1 つずつ同時に編集するモードを確かめる。"""

import os

import pytest
from gui_helpers import LEFT, NONE, RIGHT, wait

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from retro_music_master.gui.settings import load_settings

SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture
def dual(window, monkeypatch):
    """ベースとドラムを選び、両方の音域を表示した画面を返す。"""
    monkeypatch.setattr(QApplication, "doubleClickInterval", lambda: 60)
    state, view = window._state, window._roll.view
    # ベースの音符を、ドラムの鍵（36）の行と、割り当てのない行（40）に置く
    for track in state.song["tracks"]:
        if track["id"] in ("bass", "drums"):
            assert state.apply([{"op": "remove_notes", "ids": [n["id"] for n in track["notes"]]}])
    notes = [{"start": 0, "length": 960, "pitch": p, "velocity": 90} for p in (36, 40)]
    assert state.apply([{"op": "add_notes", "track": "bass", "notes": notes}])
    window._tracks.set_mode(True)
    state.select_track("bass")
    state.select_track("drums")
    view.move(tick=0, row=119 - 60)
    return window


def spot(window, tick, pitch):
    view = window._roll.view
    return QPoint(round(view.x(tick)), round(view.y(pitch) + view.key_height / 2))


def add(window, tick, pitch):
    """長さ 240 の音符を加える。空いた場所ではドラッグ、音符の上ではダブルクリックを使う。"""
    place = spot(window, tick, pitch)
    if window._roll.notes._note_at(QPointF(place))[1] is None:
        start = tick // 120 * 120
        drag(window, spot(window, start + 20, pitch), spot(window, start + 220, pitch))
        return
    window._actions.length = 240
    QTest.mouseClick(window._roll.notes, LEFT, NONE, place)
    QTest.mouseDClick(window._roll.notes, LEFT, NONE, place)
    QTest.mouseRelease(window._roll.notes, LEFT, NONE, place)


def drag(window, start, end, modifiers=NONE, button=LEFT):
    notes = window._roll.notes
    QTest.mousePress(notes, button, modifiers, start)
    QTest.mouseMove(notes, (start + end) / 2)
    QTest.mouseMove(notes, end)
    QTest.mouseRelease(notes, button, modifiers, end)


def pitches(window, name):
    return [note["pitch"] for note in window._state.tables[name].notes]


def row_place(window, name):
    table = window._tracks._table
    row = [track["id"] for track in window._state.song["tracks"]].index(name)
    return QPoint(20, table.rowViewportPosition(row) + table.rowHeight(row) // 2)


def click(window, name, button=LEFT):
    QTest.mouseClick(window._tracks._table.viewport(), button, NONE, row_place(window, name))


def test_input_goes_to_the_drum_rows_first(dual):
    """ドラムを割り当てた行はドラム、ほかの行は音色のトラックに入力する。"""
    state = dual._state
    row = dual._roll.view.row
    assert state.editable == ("bass", "drums")
    add(dual, 1920, 38)
    assert pitches(dual, "drums") == [38] and state.track_id == "drums"
    add(dual, 1920, 41)
    assert pitches(dual, "bass") == [36, 40, 41] and state.track_id == "bass"
    # ベースの音符の上にも、ドラムの音符を置ける
    add(dual, 500, 36)
    assert sorted(pitches(dual, "drums")) == [36, 38] and pitches(dual, "bass").count(36) == 1
    # 同じ場所には、それ以上置かない
    add(dual, 500, 36)
    assert len(pitches(dual, "drums")) == 2
    # 音符の操作で対象が移っても、見ている位置は変わらない
    assert dual._roll.view.row == row


def test_overlapping_notes(dual):
    """重なった音符はドラムを優先し、重なっていないベースは、ドラムの行でも直せる。"""
    state, notes = dual._state, dual._roll.notes
    add(dual, 500, 36)
    QTest.mouseClick(notes, LEFT, NONE, spot(dual, 600, 36))
    assert state.track_id == "drums" and state.note["start"] == 480
    QTest.mouseClick(notes, LEFT, NONE, spot(dual, 200, 36))
    assert state.track_id == "bass" and state.note["start"] == 0
    # もう一方のトラックの音符は、選択に加えずに選び直す
    QTest.mouseClick(notes, LEFT, SHIFT, spot(dual, 600, 36))
    assert state.track_id == "drums" and len(state.selected) == 1
    # ドラムの行へ動かしても、ベースのままとする
    drag(dual, spot(dual, 200, 40), spot(dual, 200, 38))
    assert sorted(pitches(dual, "bass")) == [36, 38] and pitches(dual, "drums") == [36]


def test_band_selects_one_track(dual):
    state = dual._state
    add(dual, 500, 36)
    drag(dual, spot(dual, 1300, 44), spot(dual, 100, 34), button=RIGHT)
    assert state.track_id == "drums" and len(state.selected) == 1
    # ドラムがない範囲では、音色のトラックから選ぶ
    drag(dual, spot(dual, 1300, 41), spot(dual, 100, 39), button=RIGHT)
    assert state.track_id == "bass" and state.note["pitch"] == 40
    # 選択に加える場合は、範囲にドラムがあっても、同じトラックから選ぶ
    drag(dual, spot(dual, 1300, 44), spot(dual, 100, 34), SHIFT, RIGHT)
    assert state.track_id == "bass" and len(state.selected) == 2
    drag(dual, spot(dual, 3000, 50), spot(dual, 2500, 48), button=RIGHT)
    assert not state.selected


def test_click_again_releases_the_drum(dual):
    state = dual._state
    click(dual, "drums")
    assert state.drum_id == "drums"
    wait(lambda: state.drum_id is None)
    assert state.track_id == "bass" and state.editable == ("bass",) and not state.drum_rows
    assert dual._tracks.mode.currentData() is True
    # 外している間は、ドラムの行にもベースを入力できる
    add(dual, 1920, 38)
    assert 38 in pitches(dual, "bass")
    click(dual, "drums")
    QTest.qWait(150)
    assert state.editable == ("bass", "drums") and state.track_id == "drums"
    # ほかのトラックから戻るクリックでは、対象にするだけで外さない
    for name in ("bass", "melody"):
        click(dual, name)
        click(dual, "drums")
        QTest.qWait(150)
        assert state.editable == (name, "drums") and state.track_id == "drums"
    click(dual, "bass")
    click(dual, "drums")
    # 対象になってから、もう一度押すと外れる
    QTest.qWait(150)
    click(dual, "drums")
    wait(lambda: state.drum_id is None)
    # 音色のトラックは、もう一度押しても外れない
    click(dual, "bass")
    QTest.qWait(150)
    assert state.editable == ("bass",)


def test_selected_tracks_are_checked(dual):
    state, table = dual._state, dual._tracks._table

    def checked():
        """赤いチェックマークがあるトラックを返す。"""
        found = []
        for row, track in enumerate(state.song["tracks"]):
            image = table.item(row, 0).icon().pixmap(64, 64).toImage()
            colors = {image.pixelColor(x, y).name() for x in range(64) for y in range(64)}
            if "#ff2a2a" in colors:
                found.append(track["id"])
        return found

    assert sorted(checked()) == ["bass", "drums"]
    click(dual, "melody")
    assert sorted(checked()) == ["drums", "melody"]
    # 帯は、対象のトラックだけに示す
    assert len({item.row() for item in table.selectedItems()}) == 1
    state.release_drum()
    assert checked() == ["melody"]
    dual._tracks.set_mode(False)
    assert checked() == []


def test_other_operations_keep_the_drum(dual):
    """ダブルクリック、右クリック、ドラッグでは、選択から外さない。"""
    state, table = dual._state, dual._tracks._table
    view, place = table.viewport(), row_place(dual, "drums")
    QTest.mouseClick(view, LEFT, NONE, place)
    QTest.mouseDClick(view, LEFT, NONE, place)
    QTest.qWait(150)
    assert state.drum_id == "drums"
    QTest.keyClick(view.focusWidget() or view, Qt.Key.Key_Escape)
    QTest.mousePress(view, Qt.MouseButton.RightButton, NONE, place)
    QTest.mouseRelease(view, Qt.MouseButton.RightButton, NONE, place)
    QTest.mousePress(view, LEFT, NONE, place)
    QTest.mouseMove(view, QPoint(20, 3))
    QTest.mouseRelease(view, LEFT, NONE, QPoint(20, 3))
    QTest.qWait(150)
    assert state.song["tracks"][0]["id"] == "drums"
    assert state.editable == ("bass", "drums")


def test_mode_remembers_the_drum(dual):
    state, panel = dual._state, dual._tracks
    state.select_track("bass")
    row = dual._roll.view.row
    panel.set_mode(False)
    assert state.editable == ("bass",) and state.track_id == "bass"
    panel.set_mode(True)
    assert state.editable == ("bass", "drums") and state.track_id == "bass"
    assert dual._roll.view.row == row
    # 単一の間に選んだトラックも引き継ぐ
    panel.set_mode(False)
    state.select_track("melody")
    state.select_track("drums")
    assert state.editable == ("drums",)
    panel.set_mode(True)
    assert state.editable == ("melody", "drums")
    assert dual._settings.dual is True


def test_removing_tracks(dual):
    state, panel = dual._state, dual._tracks
    panel.remove()
    assert state.drum_id is None and state.editable == ("bass",) and state.track_id == "bass"
    panel.add("drum")
    drum = state.track_id
    assert state.editable == ("bass", drum)
    state.select_track("bass")
    panel.remove()
    # 音色のトラックは、必ず 1 つ選ぶ
    assert state.editable == (state.song["tracks"][0]["id"], drum)
    # 音色のトラックがなければ、ドラムだけを編集し、選択から外さない
    names = [track["id"] for track in state.song["tracks"] if track["type"] != "drum"]
    state.apply([{"op": "remove_track", "id": name} for name in names])
    assert state.editable == (drum,) and not state.drum_rows
    click(dual, drum)
    QTest.qWait(150)
    assert state.track_id == drum
    assert not dual.grab().isNull()


def test_keyboard_plays_the_input_track(dual, monkeypatch):
    pressed = []
    monkeypatch.setattr(dual._engine, "press", lambda *values: pressed.append(values))
    for pitch in (36, 41):
        QTest.mouseClick(dual._roll.keys, LEFT, NONE, QPoint(80, spot(dual, 0, pitch).y()))
    assert pressed == [("drums", 36), ("bass", 41)]


def test_setting_is_restored(window):
    window._tracks.set_mode(True)
    window.close()
    assert load_settings()[0].dual is True


def test_lower_notes_are_visible(dual):
    """重なっても、ドラムの上下から音色の音符が見える。"""
    state, view = dual._state, dual._roll.view
    add(dual, 500, 36)
    state.select(())
    image = dual._roll.notes.grab().toImage()
    ratio = image.devicePixelRatio()

    def color(part):
        y = view.y(36) + view.key_height * part
        return image.pixelColor(round(view.x(560) * ratio), round(y * ratio))

    assert abs(color(0.1).hslHue() - color(0.5).hslHue()) > 20
