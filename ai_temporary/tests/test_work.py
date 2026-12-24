"""AI の作業状態と、作業中に画面の操作を止める動作を確かめる。"""

import json
import threading
from datetime import datetime, timedelta

import pytest
from gui_helpers import LEFT, NONE, change, wait
from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from retro_music_master import work
from retro_music_master.gui.main_window import MainWindow
from retro_music_master.gui.session import Choice
from retro_music_master.gui.work_request import DISCARD, REFUSE, START
from retro_music_master.issues import WorkError
from retro_music_master.work import State


def age(folder, seconds):
    """最後の操作を、指定した秒数だけ前にする。"""
    path = folder / "work.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["updated"] = (datetime.now().astimezone() - timedelta(seconds=seconds)).isoformat()
    path.write_text(json.dumps(document), encoding="utf-8")


def edit(run, song, revision=1, *options):
    return run("edit", str(song), "--revision", str(revision), "--set", "volume=0.4", *options)


def revision(song):
    return json.loads(song.read_text(encoding="utf-8"))["revision"]


# ---- コマンド ----


def test_begin_note_end(run):
    assert run("work", "begin", "町の曲を作成中")[1]["result"] == {
        "state": "active",
        "text": "町の曲を作成中",
    }
    started = work.read().started
    assert run("work", "note", "低音を\n調整中")[1]["result"]["text"] == "低音を 調整中"
    assert (work.read().started, work.read().text) == (started, "低音を 調整中")
    assert run("work", "end")[1]["result"] == {"state": "idle", "ended": True}
    assert run("work", "end")[1]["result"] == {"state": "idle", "ended": False}
    code, document = run("work", "note", "x")
    assert (code, document["errors"][0]["code"]) == (7, "not_working")


@pytest.mark.parametrize(
    "arguments", [(), ("x",), ("begin",), ("begin", " "), ("begin", "x" * 201), ("note",), ("end", "x")]
)
def test_invalid_arguments(run, arguments):
    assert run("work", *arguments)[0] == 2
    assert work.read().state is State.IDLE


def test_only_changes_start_work(run, song):
    now = revision(song)
    run("show", str(song))
    run("analyze", str(song), "--score-only")
    edit(run, song, now, "--dry-run")
    assert work.read().state is State.IDLE
    assert edit(run, song, now)[0] == 0
    assert work.read().state is State.ACTIVE
    assert "field" in work.read().text


def test_commands_keep_work_alive(run, song, work_folder):
    run("work", "begin", "x")
    age(work_folder, 200)
    run("show", str(song))
    assert work.read().quiet < 100
    assert work.read().text == "x"
    # 失敗したコマンドの後も、AI がやり直すまで続ける
    assert edit(run, song, 999)[0] == 6
    assert work.read().state is State.ACTIVE


def test_silence_ends_work(run, song, work_folder):
    run("work", "begin", "x")
    age(work_folder, work.TIMEOUT + 1)
    assert work.read().state is State.EXPIRED
    run("show", str(song))
    assert work.read().state is State.EXPIRED
    # 続いていた場合は、次の変更でもう一度止める
    assert edit(run, song, revision(song))[0] == 0
    assert work.read().state is State.ACTIVE


def test_release_refuses_changes(run, song):
    now = revision(song)
    run("work", "begin", "x")
    work.release()
    code, document = edit(run, song, now)
    assert (code, document["errors"][0]["code"]) == (7, "work_released")
    assert revision(song) == now
    assert run("show", str(song))[0] == 0
    assert run("work", "note", "y")[0] == 7
    run("work", "begin", "y")
    assert edit(run, song, now)[0] == 0
    # 応答を終えた後の次の依頼では、断らない
    work.release()
    run("work", "end")
    assert edit(run, song, now + 1)[0] == 0


@pytest.mark.parametrize("content", [b"", b"{", b"[]", b'{"format": "x"}', b"\xff"])
def test_broken_state_is_ignored(work_folder, content):
    (work_folder / "work.json").write_bytes(content)
    assert work.read().state is State.IDLE
    work.begin("x")
    assert work.read().state is State.ACTIVE


def test_display_failure_does_not_stop_changes(run, song, monkeypatch, tmp_path):
    (tmp_path / "file").write_bytes(b"")
    monkeypatch.setenv(work.FOLDER_VARIABLE, str(tmp_path / "file"))
    assert edit(run, song, revision(song))[0] == 0
    assert run("work", "begin", "x")[0] == 3


# ---- 画面 ----


def begin(window, text="町の曲を作成中"):
    # 目印を残す前に始まった場合と同じにし、確認を挟まない
    window._start_request.stop()
    work.begin(text)
    window._check_work()


def end(window):
    work.end()
    window._check_work()


def test_covers_the_whole_window(window):
    begin(window, "<b>町</b>")
    lock = window._lock
    assert lock.isVisible() and lock.geometry() == window.rect()
    assert (lock.title.text(), lock.text.text()) == ("AI が作業中です", "<b>町</b>")
    assert "経過 0 分" in lock.detail.text()
    # いちばん上にあり、操作バーと状態の表示も覆う
    assert window.childAt(5, 5) is lock
    assert window.childAt(window.width() - 5, window.height() - 5) is lock
    window.resize(1200, 700)
    assert lock.geometry() == window.rect()
    end(window)
    assert not lock.isVisible()


def test_every_input_is_blocked(window, song):
    state, view, notes = window._state, window._roll.view, window._roll.notes
    begin(window)
    before, tick = window._session.editor.song, view.tick
    place = QPoint(notes.width() // 2, notes.height() // 2)
    QTest.mouseDClick(notes, LEFT, NONE, place)
    QTest.mouseClick(window, LEFT, NONE, QPoint(5, 5))
    for key in (Qt.Key.Key_Space, Qt.Key.Key_L, Qt.Key.Key_C, Qt.Key.Key_Delete):
        for target in (window, notes, window._lock):
            QTest.keyClick(target, key)
    QTest.keyClick(window, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(song))])
    action = Qt.DropAction.CopyAction
    event = QDragEnterEvent(QPoint(5, 5), action, data, LEFT, NONE)
    event.ignore()
    QApplication.sendEvent(window, event)
    assert not event.isAccepted()
    assert window._session.editor.song is before and view.tick == tick
    assert window._session.path == song and not state.selected
    assert not window._engine.status().playing and not window.compare_action.isChecked()
    end(window)
    QTest.keyClick(window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    assert state.selected


def test_playback_stops(window):
    window.toggle_play()
    assert window._engine.status().playing
    begin(window)
    wait(lambda: not window._engine.status().playing)


def test_dialogs_and_menus_are_closed(window):
    dialog = QDialog(window)
    dialog.setModal(True)
    dialog.show()
    begin(window)
    assert not dialog.isVisible() and window._lock.isVisible()


def test_updates_appear_under_the_cover(window, song):
    begin(window)
    names = [note["id"] for note in window._state.track["notes"][:2]]
    for name in names:

        def louder(document, name=name):
            notes = (note for track in document["tracks"] for note in track["notes"])
            next(note for note in notes if note["id"] == name)["velocity"] = 33

        change(song, louder)
        window._check_disk()
        assert next(n for n in window._state.track["notes"] if n["id"] == name)["velocity"] == 33
    # 作業中に変わった音符を、まとめて強調する
    assert window._state.highlighted == set(names)
    end(window)
    assert window._state.highlighted == set(names)
    assert "終わりました" in window._notice.text()


def test_unsaved_changes_wait_for_the_end(window, song, monkeypatch):
    window.edit([{"op": "set", "path": "volume", "value": 0.33}])
    begin(window)
    change(song, lambda document: document.update(name="AI の版"))
    # 予期しない確認が出れば、ここで失敗する
    window._check_disk()
    assert window._state.song["volume"] == 0.33
    asked = []
    monkeypatch.setattr(
        window._session, "ask", lambda *arguments: asked.append(arguments) or Choice.LATER
    )
    end(window)
    assert len(asked) == 1 and window._state.song["volume"] == 0.33


def test_forced_release(window):
    begin(window)
    lock = window._lock
    QTest.mouseClick(lock.ask, LEFT)
    assert lock.accept.isVisible() and not lock.ask.isVisible()
    QTest.mouseClick(lock.cancel, LEFT)
    assert lock.active and lock.ask.isVisible()
    QTest.mouseClick(lock.ask, LEFT)
    QTest.mouseClick(lock.accept, LEFT)
    assert not lock.active and not lock.isVisible()
    assert work.read().state is State.RELEASED
    assert "強制解除しました" in window._notice.text()


def test_interrupted_work_is_released(window, work_folder):
    begin(window)
    age(work_folder, 130)
    window._check_work()
    assert window._lock.active and "自動で解除" in window._lock.detail.text()
    age(work_folder, work.TIMEOUT + 1)
    window._check_work()
    assert not window._lock.active and "途絶えた" in window._notice.text()


def test_closing_while_working(window, monkeypatch):
    """窓は作業中も閉じられ、未保存の変更の確認も操作できる。"""
    window.edit([{"op": "set", "path": "volume", "value": 0.33}])
    begin(window)
    clicked = []

    def answer(box):
        box.show()
        clicked.append(box.buttons()[0].isVisible())
        QTest.mouseClick(box.escapeButton(), LEFT)
        assert not box.isVisible()

    monkeypatch.setattr(QMessageBox, "exec", answer)
    window.close()
    assert clicked == [True] and window.isVisible() and window._lock.active


def test_window_opens_locked(application, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    work.begin("x")
    window = MainWindow()
    window.show()
    assert window._lock.isVisible() and window._lock.geometry() == window.rect()
    window.close()
    assert not window._lock.active


def test_watches_the_state(window):
    work.begin("x")
    wait(lambda: window._lock.active, 5)
    work.end()
    wait(lambda: not window._lock.active, 5)


# ---- 作業を始めるときの確認 ----


def attempt(action):
    """AI のコマンドの代わりに、別のスレッドで作業を始める。"""
    result = {}

    def run():
        try:
            action()
        except Exception as error:
            result["error"] = error

    thread = threading.Thread(target=run)
    thread.start()
    result["thread"] = thread
    return result


def asked(window):
    """確認が出るまで待つ。"""

    def shown():
        window._check_work()
        return window._start_request.box

    wait(shown)
    return window._start_request.box


def press(window, label):
    box = asked(window)
    assert {button.text() for button in box.buttons()} == {START, DISCARD, REFUSE}
    QTest.mouseClick(next(b for b in box.buttons() if b.text() == label), LEFT)


@pytest.mark.parametrize("action", [work.begin, work.touch])
@pytest.mark.parametrize("label", [START, DISCARD, REFUSE])
def test_unsaved_changes_are_asked(window, song, action, label):
    before = json.loads(song.read_text(encoding="utf-8"))["volume"]
    window.edit([{"op": "set", "path": "volume", "value": 0.33}])
    result = attempt(lambda: action("取得音"))
    assert "取得音" in asked(window).informativeText() and not window._lock.active
    press(window, label)
    result["thread"].join(10)
    window._check_work()
    assert window._session.editor.dirty == (label == REFUSE)
    assert (json.loads(song.read_text(encoding="utf-8"))["volume"] == before) == (label != START)
    assert window._state.song["volume"] == (before if label == DISCARD else 0.33)
    assert window._lock.active == (label != REFUSE)
    if label == REFUSE:
        assert result["error"].issues[0].code == "work_refused"
        assert work.read().state is State.IDLE
    else:
        assert "error" not in result and work.read().text == "取得音"


def test_unsaved_new_document_is_discarded(window):
    window._session.create()
    window.edit([{"op": "set", "path": "volume", "value": 0.33}])
    result = attempt(lambda: work.begin("x"))
    press(window, DISCARD)
    result["thread"].join(10)
    assert "error" not in result and not window._session.editor.dirty and work.read().state is State.ACTIVE


def test_failed_save_does_not_start(window, monkeypatch):
    window.edit([{"op": "set", "path": "volume", "value": 0.33}])
    monkeypatch.setattr(window._start_request, "_save", lambda: False)
    result = attempt(lambda: work.begin("x"))
    press(window, START)
    result["thread"].join(10)
    assert "保存できなかった" in str(result["error"].issues[0].message)
    assert window._session.editor.dirty and work.read().state is State.IDLE


def test_unanswered_request_is_withdrawn(window, monkeypatch):
    window.edit([{"op": "set", "path": "volume", "value": 0.33}])
    work.release()
    monkeypatch.setattr(work, "WAIT", 1)
    result = attempt(lambda: work.begin("x"))
    asked(window)
    # 待っている間は、別の作業を始められない
    with pytest.raises(WorkError):
        work.begin("y")
    result["thread"].join(10)
    window._check_work()
    assert result["error"].issues[0].code == "work_waiting"
    assert window._start_request.box is None and window._session.editor.dirty and "待つのをやめた" in window._notice.text()


def test_released_state_survives_a_refusal(window):
    work.begin("x")
    work.release()
    window.edit([{"op": "set", "path": "volume", "value": 0.33}])
    result = attempt(lambda: work.begin("y"))
    press(window, REFUSE)
    result["thread"].join(10)
    assert "error" in result and work.read().state is State.RELEASED


def test_mark_follows_unsaved_changes(window, work_folder):
    marks = work_folder / "unsaved"
    window.edit([{"op": "set", "path": "volume", "value": 0.33}])
    assert len(list(marks.glob("*.lock"))) == 1
    window._session.undo()
    assert not list(marks.glob("*.lock"))
    # 異常終了した画面の目印と、途絶えた要求は、作業の開始を妨げない
    (marks / "old.lock").write_bytes(b"")
    work.begin("x")
    assert work.read().state is State.ACTIVE and not list(marks.glob("*.lock"))
