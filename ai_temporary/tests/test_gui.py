"""画面の表示と操作を、画面を出さずに確かめる。"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from gui_helpers import LEFT, NONE, change, drag, wait

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QAction, QIcon, QScreen, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from retro_music_master.gui.app import ICON
from retro_music_master.gui.device import PlaybackError
from retro_music_master.gui.disk import Change, DiskSong
from retro_music_master.gui.main_window import MainWindow
from retro_music_master.gui.painting import playhead_color
from retro_music_master.gui.roll import key_label
from retro_music_master.gui.settings import load_settings, settings_folder

ROOT = Path(__file__).resolve().parents[2]
FIELD = ROOT / "Samples" / "field"


def wheel(widget, steps, modifiers=NONE):
    center = QPointF(widget.width() / 2, widget.height() / 2)
    event = QWheelEvent(
        center,
        widget.mapToGlobal(center),
        QPoint(),
        QPoint(0, 120 * steps),
        Qt.MouseButton.NoButton,
        modifiers,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)


def test_icon_can_be_read(window):
    icon = QIcon(str(ICON))
    assert icon.availableSizes() == [QSize(32, 32)]
    assert icon.pixmap(QSize(32, 32)).toImage().hasAlphaChannel()


def test_shows_the_song(window, song):
    document = json.loads(song.read_text(encoding="utf-8"))
    state, table = window._state, window._tracks._table
    assert document["name"] in window.windowTitle()
    names = [table.item(row, 0).text() for row in range(table.rowCount())]
    assert names == [track["name"] for track in document["tracks"]]
    assert window._tones._table.rowCount() == len(document["tones"])
    # 音符のある音域が見えている
    view = window._roll.view
    pitches = [note["pitch"] for note in state.track["notes"]]
    middle = (min(pitches) + max(pitches)) // 2
    assert 0 <= view.y(middle) < window._roll.notes.height()
    wait(lambda: "dB" in window._peak.text())
    assert not window.grab().isNull()


def test_empty_window(application, tmp_path, monkeypatch):
    monkeypatch.setenv("RMM_SYSTEM", str(tmp_path / "RetroMusicMaster"))
    window = MainWindow()
    window.show()
    assert not window.grab().isNull()
    # 起動した直後から、保存先を決めずに編集と再生ができる
    assert window._session.path is None and window.play_action.isEnabled()
    assert "まだ保存していない" in window._unsaved.text()
    QTest.keyClick(window, Qt.Key.Key_Home)
    window.close()


def test_every_track_and_curve_can_be_drawn(window):
    for track in window._state.song["tracks"]:
        window._state.select_track(track["id"])
        for index in range(window._roll.kinds.count()):
            window._roll.kinds.setCurrentIndex(index)
            assert not window.grab().isNull()
    pitch = window._roll.kinds.findData("pitch_curve")
    assert window._state.track["type"] == "drum"
    assert pitch == -1


def test_notes_are_drawn_where_they_are(window):
    """描いた音符の位置と色が、曲の内容と一致する。"""
    state, view, widget = window._state, window._roll.view, window._roll.notes
    state.set_options(show_others=False)
    note = state.track["notes"][0]
    image = widget.grab().toImage()
    ratio = image.devicePixelRatio()

    def color(tick, pitch):
        x, y = view.x(tick), view.y(pitch) + view.key_height / 2
        return image.pixelColor(round(x * ratio), round(y * ratio))

    inside = color(note["start"] + note["length"] / 2, note["pitch"])
    assert inside.saturation() > 100
    assert color(note["start"] + note["length"] / 2, note["pitch"] + 1).saturation() < 50


def test_select_a_note(window):
    state, view, widget = window._state, window._roll.view, window._roll.notes
    note = state.track["notes"][1]
    x = view.x(note["start"] + note["length"] / 2)
    y = view.y(note["pitch"]) + view.key_height / 2
    QTest.mouseClick(widget, LEFT, NONE, QPoint(round(x), round(y)))
    assert state.note is note
    assert window._values.length.value() == note["length"]
    QTest.mouseClick(widget, LEFT, NONE, QPoint(widget.width() - 2, 2))
    assert state.note is None


def test_ruler_moves_and_selects_a_range(window):
    state, view, ruler = window._state, window._roll.view, window._roll.ruler
    QTest.mouseClick(ruler, LEFT, NONE, QPoint(round(view.x(1925)), 5))
    assert state.tick == 1920
    assert window._engine.status().tick == 1920
    drag(ruler, view.x(3840), view.x(5760))
    assert state.span == (3840, 5760) and state.tick == 3840
    # 範囲の中のクリックでは範囲を保ち、外では解除する
    QTest.mouseClick(ruler, LEFT, NONE, QPoint(round(view.x(4800)), 5))
    assert state.span == (3840, 5760) and state.tick == 4800
    QTest.mouseClick(ruler, LEFT, NONE, QPoint(round(view.x(480)), 5))
    assert state.span is None and state.tick == 480


def test_wheel_on_the_ruler_changes_the_bar_width(window):
    """曲を開いたときの幅から 4 倍までの間で、マウスの位置を保って変える。"""
    view, ruler = window._roll.view, window._roll.ruler
    opened, row = view.scale, view.row
    wheel(ruler, -1)
    assert view.scale == opened
    view.move(tick=3840)
    tick = view.tick_at(ruler.width() / 2)
    wheel(ruler, 1)
    assert opened < view.scale < opened * 4 and view.row == row
    assert abs(view.tick_at(ruler.width() / 2) - tick) < 1
    wheel(ruler, 20)
    assert view.scale == pytest.approx(opened * 4)
    wheel(ruler, -20)
    assert view.scale == pytest.approx(opened)
    # 曲全体の表示で範囲より狭めた後も、下へ回して広がることはない
    state = window._state
    state.apply([{"op": "set", "path": "length", "value": state.end * 4}])
    view.fit()
    narrow = view.scale
    assert narrow < opened
    wheel(ruler, -1)
    assert view.scale == narrow
    wheel(ruler, 1)
    assert view.scale > narrow


def test_control_wheel_matches_the_ruler(window):
    """音符の上の Ctrl＋ホイールは、目盛りの上のホイールと同じ動作にする。"""
    view, roll = window._roll.view, window._roll
    opened, control = view.scale, Qt.KeyboardModifier.ControlModifier
    for steps in (-1, 1, 2, 20, -1, -20):
        view.move(tick=1920)
        start = view.place
        wheel(roll.ruler, steps)
        expected = view.place
        view.restore(start)
        wheel(roll.notes, steps, control)
        assert view.place == expected
    assert view.scale == pytest.approx(opened)


def test_control_wheel_on_the_keys(window):
    """鍵の高さを、マウスの位置を保って、標準から 2 倍までの間で変える。"""
    view, keys = window._roll.view, window._roll.keys
    control = Qt.KeyboardModifier.ControlModifier
    standard, scale = view.key_height, view.scale

    def middle():
        return view.row + keys.height() / 2 / view.key_height

    view.move(row=30)
    wheel(keys, -3, control)
    assert view.key_height == standard and view.row == pytest.approx(30)
    row = middle()
    wheel(keys, 1, control)
    assert standard < view.key_height < standard * 2 and middle() == pytest.approx(row)
    wheel(keys, 20, control)
    assert view.key_height == standard * 2 and middle() == pytest.approx(row)
    wheel(keys, -20, control)
    assert view.key_height == standard and middle() == pytest.approx(row)
    # ピアノロールで範囲より低くした後も、下へ回して高くなることはない
    both = control | Qt.KeyboardModifier.ShiftModifier
    wheel(window._roll.notes, -3, both)
    low = view.key_height
    wheel(keys, -1, control)
    assert view.key_height == low < standard
    wheel(keys, 1, control)
    assert view.key_height > low and view.scale == scale


def test_double_click_extends_the_song(window):
    """最後の音符より後の小節のダブルクリックで、その小節の終わりを曲末にする。"""
    state, view, ruler = window._state, window._roll.view, window._roll.ruler
    end, bar = state.end, state.meters.bar_start(2)
    before = state.song

    def double(tick):
        view.move(tick=tick - view.ticks / 2)
        place = QPoint(round(view.x(tick)), 5)
        QTest.mouseClick(ruler, LEFT, NONE, place)
        QTest.mouseDClick(ruler, LEFT, NONE, place)
        QTest.mouseRelease(ruler, LEFT, NONE, place)

    double(end - bar / 2)
    assert state.song is before
    window.seek(1920)
    double(end + bar * 2.5)
    assert state.song["length"] == state.end == end + bar * 3
    # 曲末を決めた後も、さらに後ろへ延ばせ、音符のない範囲では縮められる
    double(end + bar * 4.5)
    assert state.end == end + bar * 5
    double(end + bar * 0.5)
    assert state.end == end + bar
    window._session.undo()
    assert state.end == end + bar * 5
    # 1 回目のクリックで動いた再生位置は、元に戻る
    window.seek(1920)
    view.move(tick=end)
    place = QPoint(round(view.x(end + bar * 5.5)), 5)
    QTest.mouseDClick(ruler, LEFT, NONE, place)
    QTest.mouseRelease(ruler, LEFT, NONE, place)
    assert state.end == end + bar * 6


def test_key_names_follow_the_mouse(window):
    view, notes, keys = window._roll.view, window._roll.notes, window._roll.keys
    names = [key_label(pitch) for pitch in range(60, 72)]
    assert names == [
        "C4", "D4♭", "D4", "D4#", "E4", "F4", "F4#", "G4", "G4#", "A4", "A4#", "B4",
    ]  # fmt: skip
    plain = keys.grab().toImage()
    pitch = view.pitch_at(notes.height() / 2)
    QTest.mouseMove(notes, QPoint(100, round(view.y(pitch) + view.key_height / 2)))
    assert keys._hovered == pitch and keys.grab().toImage() != plain
    # マウスを止めたまま表示を動かしても、重なっている高さに合わせる
    view.move(row=view.row + 3)
    assert keys._hovered == pitch - 3
    QApplication.sendEvent(notes, QEvent(QEvent.Type.Leave))
    assert keys._hovered is None


def test_range_edges_are_dragged(window):
    state, view, ruler = window._state, window._roll.view, window._roll.ruler
    snap = state.snap

    def pull(edge, target):
        # 狭い範囲でもつかめるよう、端の少し外側を押す
        grip = view.x(state.span[edge]) + (-3 if edge == 0 else 3)
        shift = view.x(target) - view.x(state.span[edge])
        drag(ruler, grip, grip + shift)

    drag(ruler, view.x(1920), view.x(5760))
    pull(0, 2880)
    assert state.span == (2880, 5760) and state.tick == 2880
    # 終了位置だけを変えても、範囲の中の再生位置は動かない
    window.seek(3840)
    pull(1, 4800)
    assert state.span == (2880, 4800) and state.tick == 3840
    # 再生位置が範囲の外になれば、開始位置へ移す
    pull(1, 3360)
    assert state.span == (2880, 3360) and state.tick == 2880
    # 反対の端は越えず、曲の範囲からも出ない
    pull(0, 5760)
    assert state.span == (3360 - snap, 3360)
    pull(1, 0)
    assert state.span == (3360 - snap, 3360)
    state.set_span((1920, 3840))
    pull(0, -4000)
    assert state.span == (0, 3840)
    view.move(tick=state.end - view.ticks / 2)
    state.set_span((state.end - 1920, state.end - 960))
    pull(1, state.end + 1000)
    assert state.span == (state.end - 1920, state.end)


def test_range_edge_click_and_cancel(window):
    state, view, ruler = window._state, window._roll.view, window._roll.ruler
    drag(ruler, view.x(1920), view.x(5760))
    grip = QPoint(round(view.x(5760)) - 4, 5)
    QTest.mouseMove(ruler, grip)
    assert ruler.cursor().shape() == Qt.CursorShape.SizeHorCursor
    QTest.mouseMove(ruler, QPoint(round(view.x(3840)), 5))
    assert ruler.cursor().shape() == Qt.CursorShape.ArrowCursor
    # 動かしている途中でやめると、元の範囲に戻る
    QTest.mousePress(ruler, LEFT, NONE, grip)
    QTest.mouseMove(ruler, grip - QPoint(60, 0))
    assert state.span[1] < 5760
    assert ruler.cancel() and state.span == (1920, 5760)
    QTest.mouseRelease(ruler, LEFT, NONE, grip)
    assert state.span == (1920, 5760)
    # つまみのない場所からのドラッグでは、これまでどおり範囲を選び直す
    drag(ruler, view.x(2880), view.x(3840))
    assert state.span == (2880, 3840)


def test_home_moves_to_the_start_of_the_range(window):
    state, view = window._state, window._roll.view
    home = next(a for a in window.findChildren(QAction) if a.text() == "|◀ 先頭へ")
    state.set_span((1920, 3840))
    # 範囲の中からも外からも、範囲の先頭へ移す
    for tick in (2880, 0, 5760):
        window.seek(tick)
        home.trigger()
        assert state.tick == 1920 == window._engine.status().tick
        assert state.span == (1920, 3840) and view.tick <= 1920
    state.set_span(None)
    home.trigger()
    assert state.tick == 0


def test_corner_moves_to_the_start(window):
    state, view, roll = window._state, window._roll.view, window._roll
    # 下の段は、テンポの欄に使う
    place = QPoint(roll.corner.width() // 2, 10)
    assert roll.corner.height() == roll.ruler.height() and roll.corner.width() > 50
    state.set_span((0, 3840))
    window.seek(1920)
    QTest.mouseClick(roll.corner, LEFT, NONE, place)
    assert state.tick == 0 == window._engine.status().tick and state.span == (0, 3840)
    # 範囲が曲頭を含まなくても、範囲は保つ
    state.set_span((1920, 3840))
    view.move(tick=1920)
    QTest.mouseClick(roll.corner, LEFT, NONE, place)
    assert state.tick == 0 and state.span == (1920, 3840) and view.tick == 0


@pytest.mark.parametrize("name", ["overview", "ruler", "notes", "changes"])
def test_playhead_is_visible_at_both_ends(window, name):
    widget, color = getattr(window._roll, name), playhead_color(window)

    def visible(columns):
        image = widget.grab().toImage()
        y = image.height() // 2 + 3
        colors = [image.pixelColor(x, y) for x in columns(image.width())]
        found = [abs(c.red() - color.red()) + abs(c.green() - color.green()) < 60 for c in colors]
        # 半分が端で切れた 1 ピクセルの線は、見えないものとして扱う
        return sum(found) >= 2

    window.seek(960)
    assert not visible(lambda width: range(4))
    window.seek(0)
    assert visible(lambda width: range(4))
    if name == "overview":
        window.seek(window._state.end)
        assert visible(lambda width: range(width - 4, width))


def test_zoom_and_scroll_keep_everything_aligned(window):
    view, notes = window._roll.view, window._roll.notes
    center = view.tick_at(notes.width() / 2)
    wheel(notes, 2, Qt.KeyboardModifier.ControlModifier)
    assert view.tick_at(notes.width() / 2) == pytest.approx(center, abs=2)
    height, row = view.key_height, view.row
    both = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
    wheel(notes, 1, both)
    assert view.key_height > height
    wheel(notes, -2)
    assert view.row > row
    tick = view.tick
    wheel(notes, -1, Qt.KeyboardModifier.ShiftModifier)
    assert view.tick > tick
    window._roll.view.fit()
    assert view.tick == 0 and view.ticks >= window._state.end
    for _ in range(40):
        wheel(notes, 5, both)
        wheel(notes, -5, Qt.KeyboardModifier.ControlModifier)
    assert not window.grab().isNull()


def test_overview_moves_the_view(window):
    view, overview = window._roll.view, window._roll.overview
    wheel(window._roll.notes, 4, Qt.KeyboardModifier.ControlModifier)
    QTest.mouseClick(overview, LEFT, NONE, QPoint(overview.width() // 2, 20))
    assert view.tick + view.ticks / 2 == pytest.approx(window._state.end / 2, rel=0.02)


def test_overview_is_not_redrawn_while_moving(window, monkeypatch):
    """曲全体の音符を描くには時間がかかるため、表示を動かすだけなら前の絵を使う。"""
    QApplication.processEvents()
    drawn = []
    monkeypatch.setattr(window._roll.overview, "_draw_notes", lambda: drawn.append(1))
    window._roll.view.zoom_bars(4, 100)
    window._roll.overview.repaint()
    assert not drawn


def test_play_and_stop_with_keys(window):
    QTest.keyClick(window, Qt.Key.Key_Space)
    assert window._engine.status().playing
    assert "停止" in window.play_action.text()
    wait(lambda: window._engine.fill(441).any())
    wait(lambda: window._state.tick > 0)
    QTest.keyClick(window, Qt.Key.Key_Escape)
    window._engine.fill(4410)
    assert not window._engine.status().playing
    QTest.keyClick(window, Qt.Key.Key_Home)
    assert window._state.tick == 0
    # メニューには、押しやすい Ctrl+Space を示す
    home = next(a for a in window.findChildren(QAction) if a.text() == "|◀ 先頭へ")
    assert home.shortcut().toString() == "Ctrl+Space" and "Home" in home.toolTip()
    # 右手でマウスを使ったまま、左手でも戻せる。再生と停止は切り替えない
    window.seek(480)
    QTest.keyClick(window, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
    assert window._state.tick == 0 and not window._engine.status().playing
    QTest.keyClick(window, Qt.Key.Key_Space)
    window.seek(480)
    QTest.keyClick(window, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
    assert window._state.tick < 480 and window._engine.status().playing
    QTest.keyClick(window, Qt.Key.Key_Space)
    assert window._engine._request.loop
    QTest.keyClick(window, Qt.Key.Key_L)
    assert not window._engine._request.loop


def test_mute_and_solo_buttons(window):
    table, names = window._tracks._table, [t["id"] for t in window._state.song["tracks"]]
    table.cellWidget(0, 1).click()
    table.cellWidget(1, 2).click()
    assert window._engine._mask == ({names[0]}, {names[1]})
    assert table.item(0, 0).font().strikeOut() and not table.item(1, 0).font().strikeOut()
    table.cellWidget(1, 2).click()
    assert window._engine._mask == ({names[0]}, frozenset())


def test_keys_and_tones_sound_while_pressed(window):
    keys = window._roll.keys
    position = QPoint(30, round(window._roll.view.y(72) + 4))
    QTest.mousePress(keys, LEFT, NONE, position)
    wait(lambda: window._engine.active)
    QTest.mouseRelease(keys, LEFT, NONE, position)
    window._engine.fill(4410)
    assert not window._engine.active
    button = window._tones._table.cellWidget(0, 1)
    QTest.mousePress(button, LEFT)
    wait(lambda: window._engine.active)
    QTest.mouseRelease(button, LEFT)
    window._engine.fill(4410)
    assert not window._engine.active


def test_external_update_is_shown_without_moving(window, song):
    state, view = window._state, window._roll.view
    wheel(window._roll.notes, 3, Qt.KeyboardModifier.ControlModifier)
    state.select_track(state.song["tracks"][1]["id"])
    window.toggle_play()
    wait(lambda: window._engine.fill(441).any())
    before = (state.track_id, view.tick, view.row, view.scale)
    changed = state.song["tracks"][0]["notes"][0]["id"]

    def edit(document):
        document["tracks"][0]["notes"][0]["pitch"] += 2
        document["tracks"][0]["notes"].pop()

    change(song, edit)
    window._check_disk()
    assert state.highlighted == {changed}
    assert "変更 1" in window._notice.text() and "削除 1" in window._notice.text()
    assert (state.track_id, view.tick, view.row, view.scale) == before
    assert window._engine.status().playing
    assert not window.grab().isNull()
    QTest.mouseClick(window._roll.notes, LEFT, NONE, QPoint(5, 5))
    assert not state.highlighted


def test_broken_or_missing_file_keeps_the_screen(window, song):
    content, shown = song.read_bytes(), window._state.song
    song.write_text("{", encoding="utf-8")
    window._check_disk()
    assert "誤り" in window._notice.text() and window._state.song is shown
    song.unlink()
    window._check_disk()
    window._check_disk()
    assert "見つかりません" in window._notice.text() and window._state.song is shown
    song.write_bytes(content)
    window._check_disk()
    assert "読めるように" in window._notice.text()


def test_disk_reports_each_change_once(song):
    disk = DiskSong(song)
    disk.load()
    assert disk.poll()[0] is Change.NONE
    change(song, lambda document: document.update(name="別名"))
    kind, content = disk.poll()
    assert kind is Change.UPDATED and content.song["name"] == "別名"
    assert disk.poll()[0] is Change.NONE
    # 音色のファイルが失われた場合も、画面に示せるようにする
    next((song.parent / "tones").iterdir()).unlink()
    kind, content = disk.poll()
    assert kind is Change.UPDATED and len(content.problems) == 1
    assert set(content.problems) <= {tone["id"] for tone in content.song["tones"]}


def test_removed_track_and_shorter_song(window, song):
    state = window._state
    state.select_track(state.song["tracks"][-1]["id"])
    state.set_muted(state.track_id, True)
    window.seek(state.end)
    state.set_span((state.end - 960, state.end))

    def edit(document):
        document["tracks"] = document["tracks"][:1]
        document["tracks"][0]["notes"] = document["tracks"][0]["notes"][:3]
        document["loop_start"] = None
        document["length"] = None

    change(song, edit)
    window._check_disk()
    assert state.track_id == state.song["tracks"][0]["id"]
    assert not state.muted and state.span is None
    window._refresh_playback()
    assert state.tick <= state.end
    assert not window.grab().isNull()


def test_open_failure_keeps_the_song(window, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append(box.informativeText()))
    broken = tmp_path / "broken.rmm.json"
    broken.write_text("{", encoding="utf-8")
    before = window._state.song
    assert not window.open(broken)
    assert shown[0] and window._state.song is before


def test_without_playback_device(window, monkeypatch):
    def fail():
        raise PlaybackError("再生機器を利用できません")

    monkeypatch.setattr(window._device, "open", fail)
    window.toggle_play()
    assert "再生機器" in window._notice.text()
    assert not window._engine.status().playing
    assert not window.grab().isNull()


def test_settings_are_restored(window, song):
    window.loop_action.setChecked(False)
    window._snap.setCurrentIndex(0)
    window.close()
    settings, problem = load_settings()
    assert problem is None
    assert (settings.loop, settings.snap, settings.recent) == (False, 480, [str(song.resolve())])
    again = MainWindow()
    assert not again.loop_action.isChecked() and again._state.snap == 480
    again.close()


@pytest.mark.parametrize("content", ["{", "[]", '{"loop": 3, "recent": [1]}', "\xff"])
def test_damaged_settings(application, tmp_path, monkeypatch, content):
    monkeypatch.setenv("RMM_SYSTEM", str(tmp_path / "RetroMusicMaster"))
    settings_folder().mkdir()
    (settings_folder() / "settings.json").write_text(content, encoding="latin-1")
    settings, problem = load_settings()
    assert problem and settings.loop is True and settings.recent == []
    window = MainWindow()
    assert window._notice.text() == problem
    window.close()


def run_gui(*arguments, tmp_path):
    environment = os.environ | {
        "QT_QPA_PLATFORM": "offscreen",
        "RMM_SYSTEM": str(tmp_path / "RetroMusicMaster"),
    }
    command = [sys.executable, "-X", "utf8", "-m", "retro_music_master", "gui", *arguments]
    result = subprocess.run(
        command, capture_output=True, env=environment, encoding="utf-8", timeout=60
    )
    return result.returncode, json.loads(result.stdout)


def test_command_rejects_a_broken_song(tmp_path):
    broken = tmp_path / "broken.rmm.json"
    broken.write_text("{", encoding="utf-8")
    code, document = run_gui(str(broken), tmp_path=tmp_path)
    assert code != 0 and document["ok"] is False


def test_start_reports_when_shown(song, tmp_path):
    """起動した画面は残るため、試験では直接起動して終わらせる。"""
    environment = os.environ | {"QT_QPA_PLATFORM": "offscreen", "RMM_SYSTEM": str(tmp_path / "RetroMusicMaster")}
    command = [sys.executable, "-I", "-X", "utf8", "-m", "retro_music_master.gui", str(song)]
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environment
    )
    try:
        assert json.loads(process.stdout.readline())["code"] == "ready"
        assert process.poll() is None
    finally:
        process.kill()
        process.wait()
        process.stdout.close()


def test_window_size_is_remembered(application, tmp_path, monkeypatch):
    monkeypatch.setenv("RMM_SYSTEM", str(tmp_path / "RetroMusicMaster"))
    area = QRect(0, 0, 2560, 1400)
    monkeypatch.setattr(QScreen, "availableGeometry", lambda _: QRect(area))

    def opened():
        window = MainWindow()
        window.show()
        return window

    window = opened()
    assert window.size() == QSize(1600, 900)
    window.resize(1234, 777)
    window.close()
    window = opened()
    assert window.size() == QSize(1234, 777)
    # 最大化して閉じても、元の大きさを残す
    window.showMaximized()
    window.close()
    assert (load_settings()[0].width, load_settings()[0].height) == (1234, 777)
    window = opened()
    assert window.isMaximized()
    window.showNormal()
    window.close()
    # 記録した大きさが画面に収まらなければ、縮める
    area.setSize(QSize(1000, 700))
    window = opened()
    assert window.width() < 1000 and window.height() < 700
    window.close()


def test_keys_are_shaded_and_sink_while_pressed(window):
    """鍵に左上からの光の縁が付き、押している間は明暗が逆になることを確かめる。"""
    keys, view = window._roll.keys, window._roll.view
    view.zoom_keys(16 / view.key_height, 0)
    view.move(row=20)

    def colors(pitch):
        image = keys.grab().toImage()
        ratio = image.devicePixelRatio()
        area = keys._key_area(pitch)
        # 縁の2画素目と面の色を、左、上、右、下、面の順に調べる
        x, y = area.right() - 12, area.center().y()
        places = (
            (1, y), (x, area.top() + 1), (area.right() - 2, y), (x, area.bottom() - 2),
            (area.center().x() + 10, y),
        )  # fmt: skip
        return [image.pixelColor(int(a * ratio), int(b * ratio)).name() for a, b in places]

    top = view.pitch_at(0)
    white = next(pitch for pitch in range(top - 6, 0, -1) if pitch % 12 == 9)
    black = white + 1
    for pitch, (face, light, dark) in (
        (white, ("#fffbf0", "#ffffff", "#d0d0d0")),
        (black, ("#404040", "#7f7f7f", "#101010")),
    ):
        # 白鍵の左側は、上下の黒鍵に隠れない中央の行を調べる
        assert colors(pitch) == [light, light, dark, dark, face]
        area = keys._key_area(pitch)
        point = QPoint(round(area.right() - 10), round(area.center().y()))
        QTest.mousePress(keys, LEFT, NONE, point)
        assert keys._pitch == pitch
        pressed = colors(pitch)
        assert pressed[:4] == [dark, dark, light, light] and pressed[4] != face
        QTest.mouseRelease(keys, LEFT, NONE, point)
        assert colors(pitch) == [light, light, dark, dark, face]


def test_white_key_beside_a_black_key_is_played(window):
    """黒鍵の右側では、そこに見えている白鍵が鳴ることを確かめる。"""
    keys, view = window._roll.keys, window._roll.view
    view.zoom_keys(16 / view.key_height, 0)
    view.move(row=20)
    black = next(pitch for pitch in range(view.pitch_at(0) - 3, 0, -1) if pitch % 12 == 6)
    top = view.y(black)
    for x, y, expected in ((10, 4, 0), (10, 12, 0), (85, 4, 1), (85, 12, -1)):
        QTest.mousePress(keys, LEFT, NONE, QPoint(x, round(top + y)))
        assert keys._pitch == black + expected
        QTest.mouseRelease(keys, LEFT, NONE)
