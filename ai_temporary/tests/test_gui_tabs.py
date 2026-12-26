"""複数の曲を開くタブと、曲の間のコピー、貼り付け。"""

import json
import shutil

import pytest

pytest.importorskip("PySide6")

from gui_helpers import LEFT, NONE, change, wait
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog

from retro_music_master import work
from retro_music_master.gui import main_window
from retro_music_master.gui.dialogs import FolderDialog
from retro_music_master.gui.main_window import MainWindow
from retro_music_master.gui.session import Choice, Session
from retro_music_master.gui.qt_dialogs import FileDialog
from retro_music_master.gui.settings import settings_folder
from retro_music_master.gui.song_tabs import MAXIMUM_SONGS
from retro_music_master.song.folder import load_song, load_tones
from retro_music_master.song.presets import load_presets

CONTROL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


def stored(path):
    return json.loads(path.read_text(encoding="utf-8"))


def volume(window, value):
    assert window.edit([{"op": "set", "path": "volume", "value": value}])


def labels(window):
    return [window._tabs.tabText(index) for index in range(window._tabs.count())]


def answer(monkeypatch, *choices):
    """どの曲の確認にも、順に答える。尋ねた曲と文言を返す。"""
    asked, rest = [], list(choices)

    def ask(session, message, _detail, _offered):
        session.asking.emit()
        asked.append((session, message))
        return rest.pop(0)

    monkeypatch.setattr(Session, "ask", ask)
    return asked


@pytest.fixture
def other(song):
    """別のフォルダにある、同じ内容で名前の違う曲。"""
    folder = song.parent.parent / "other"
    shutil.copytree(song.parent, folder)
    path = folder / song.name
    change(path, lambda document: document.update(name="別 & 曲"))
    return path


@pytest.fixture
def two(window, song, other):
    assert window.open(other)
    return window


# ---- タブ ----


def test_open_in_tabs(two, song, other):
    tabs, name = two._tabs, stored(song)["name"]
    # 起動したときの、何も変えていない曲は残さない
    assert labels(two) == [name, "別 && 曲"] and tabs.currentIndex() == 1
    assert two.windowTitle().startswith("別 & 曲")
    volume(two, 0.4)
    assert labels(two) == [name, "別 && 曲*"]
    # 開いている曲をもう一度開くと、内容を残したままタブを切り替える
    assert two.open(song) and tabs.count() == 2 and two._session.path == song
    assert two.open(other) and two._state.song["volume"] == 0.4
    two.undo_action.trigger()
    assert labels(two)[1] == "別 && 曲"


def test_switch_keeps_each_song(two, song):
    """選択、消音、再生位置、範囲、表示範囲、履歴は、曲ごとに保つ。"""
    state, view, tabs = two._state, two._roll.view, two._tabs
    track = state.song["tracks"][1]
    state.select_track(track["id"])
    state.select({track["notes"][0]["id"]})
    state.set_muted(track["id"], True)
    state.set_span((480, 1920))
    two.seek(960)
    view.zoom_bars(2, 0)
    view.move(tick=700, row=20)
    volume(two, 0.4)
    kept = (state.track_id, state.selected, state.muted, state.span, state.tick, view.place)

    QTest.mouseClick(tabs, LEFT, NONE, tabs.tabRect(0).center())
    assert two._session.path == song and state.song["volume"] != 0.4
    assert (state.muted, state.span, state.tick) == (frozenset(), None, 0)
    assert not two.undo_action.isEnabled() and two._engine._request.song is state.song
    QTest.keyClick(two, Qt.Key.Key_Tab, CONTROL)
    now = (state.track_id, state.selected, state.muted, state.span, state.tick, view.place)
    assert now == kept and state.song["volume"] == 0.4 and two.undo_action.isEnabled()
    assert two._engine.status().tick == 960 and two._engine._request.span == (480, 1920)
    assert two._engine._mask[0] == {track["id"]}


def test_typed_value_belongs_to_the_previous_song(two, song):
    """入力の途中でタブを切り替えると、切り替える前の曲で確定する。"""
    edited, before = two._session, stored(song)["volume"]
    two._volume.setFocus()
    two._volume.lineEdit().setText("0.35")
    two._tabs.step(-1)
    assert edited.editor.song["volume"] == 0.35 and edited.editor.dirty
    assert two._state.song["volume"] == before and not two._session.editor.dirty


def test_switch_stops_playing(two):
    two.toggle_play()
    assert two._engine.status().playing
    two._tabs.step(1)
    assert not two._engine.status().playing


def test_moved_tabs_stay_with_songs(two, song, other):
    tabs = two._tabs
    tabs.moveTab(1, 0)
    assert [item.path for item in tabs.sessions] == [other, song]
    assert two._session.path == other and tabs.currentIndex() == 0
    tabs.setCurrentIndex(1)
    assert two._session.path == song


def test_limit(window, tmp_path, song):
    tabs = window._tabs
    for _ in range(MAXIMUM_SONGS - 1):
        assert tabs.create()
        volume(window, 0.33)
    assert tabs.count() == MAXIMUM_SONGS and not tabs.create()
    assert str(MAXIMUM_SONGS) in window._notice.text()
    assert not window.open(tmp_path / "none.rmm.json") and tabs.count() == MAXIMUM_SONGS
    # 開いている曲へは切り替えられる
    assert window.open(song) and window._session.path == song


def test_unreadable_song_adds_no_tab(window, tmp_path, song, monkeypatch):
    reports = []
    monkeypatch.setattr(Session, "report", lambda *_: reports.append(1))
    assert not window.open(tmp_path / "none.rmm.json")
    assert reports and window._tabs.count() == 1 and window._session.path == song


def test_choose_several_songs(window, song, other, monkeypatch):
    names = ([str(song), str(other)], "")
    monkeypatch.setattr(FileDialog, "getOpenFileNames", lambda *_: names)
    window.open_action.trigger()
    assert [item.path for item in window._tabs.sessions] == [song, other]


def test_close(two, song, other, monkeypatch):
    tabs = two._tabs
    first, second = tabs.sessions
    asked = answer(monkeypatch, Choice.DISCARD)
    # 表示していない曲を閉じても、表示中の曲は変わらない
    tabs.tabCloseRequested.emit(0)
    assert tabs.sessions == [second] and two._session is second and not asked
    volume(two, 0.4)
    QTest.keyClick(two, Qt.Key.Key_W, CONTROL)
    # 最後の曲を閉じると、新しい曲になる
    assert len(asked) == 1 and tabs.count() == 1 and two._session.untouched
    assert stored(other)["volume"] != 0.4


def right_click(window, point):
    """タブを右クリックし、出たメニューの項目を、名前で引けるようにして返す。"""
    menus = []
    make = type(window)._tab_menu

    def keep():
        menus.append(make(window))
        return menus[-1]

    window._tab_menu = keep
    reason = QContextMenuEvent.Reason.Mouse
    window._tabs.contextMenuEvent(QContextMenuEvent(reason, point, point))
    if not menus:
        return None
    items = {item.text().split("\t")[0]: item for item in menus[0].actions() if item.text()}
    menus[0].hide()
    return items


def tab_items(window, index):
    return right_click(window, window._tabs.tabRect(index).center())


def test_tab_menu(two, song, other, monkeypatch):
    before = labels(two)
    items = tab_items(two, 0)
    # 先に、右クリックした曲を示す
    assert two._session.path == song and all(item.isEnabled() for item in items.values())
    assert list(items) == [
        "保存", "別の曲フォルダに保存…", "複製", "閉じる", "ほかのタブをすべて閉じる",
        "ファイルの場所を開く",
    ]  # fmt: skip
    assert right_click(two, QPoint(5000, 5)) is None
    volume(two, 0.3)
    tab_items(two, 0)["保存"].trigger()
    assert labels(two) == before and stored(song)["volume"] == 0.3
    opened = []
    monkeypatch.setattr(main_window, "open_folder", lambda path: opened.append(path) or True)
    tab_items(two, 1)["ファイルの場所を開く"].trigger()
    assert opened == [other.parent]
    tab_items(two, 0)["複製"].trigger()
    assert labels(two)[2] == f"{before[0]}(1)*"
    tab_items(two, 1)["閉じる"].trigger()
    assert labels(two) == [before[0], f"{before[0]}(1)*"]


def test_tab_menu_of_a_new_song(window):
    window._tabs.current.start()
    while len(window._tabs.sessions) > 1:
        window._tabs.close_song(window._tabs.sessions[0])
    items = tab_items(window, 0)
    enabled = [name for name, item in items.items() if item.isEnabled()]
    assert enabled == ["保存", "別の曲フォルダに保存…", "閉じる"]


def test_close_others(two, song, monkeypatch):
    for index in (0, 1):
        two._tabs.setCurrentIndex(index)
        volume(two, 0.3)
    assert two._tabs.duplicate()
    before = labels(two)
    asked = answer(monkeypatch, Choice.DISCARD, Choice.LATER)
    tab_items(two, 0)["ほかのタブをすべて閉じる"].trigger()
    # 1 つでも取りやめたら、破棄と答えた曲も残す
    assert len(asked) == 2 and labels(two) == before
    answer(monkeypatch, Choice.DISCARD, Choice.DISCARD)
    tab_items(two, 0)["ほかのタブをすべて閉じる"].trigger()
    assert labels(two) == before[:1] and two._session.path == song
    assert two._session.editor.dirty and stored(song)["volume"] != 0.3


def test_duplicate(two, other, tmp_path, monkeypatch):
    """未保存の変更と音色ごと写す。複製を変えても、元の曲は変わらない。"""
    state, tabs, source = two._state, two._tabs, two._session
    volume(two, 0.4)
    before = source.editor.content
    content = other.read_bytes()
    two._volume.setFocus()
    two._volume.lineEdit().setText("0.35")
    two.duplicate_action.trigger()
    copied = two._session
    # 入力中の値も確定して写す
    assert source.editor.song["volume"] == state.song["volume"] == 0.35
    assert copied is not source and copied.path is None and labels(two)[-1] == "別 && 曲(1)*"
    assert state.song["tracks"] == before.song["tracks"]
    assert state.content.tones == before.tones and not state.content.problems
    # 元の曲からでも複製からでも、使っていない番号を付ける
    two.duplicate_action.trigger()
    assert state.song["name"] == "別 & 曲(2)"
    tabs.activate(source)
    two.duplicate_action.trigger()
    assert state.song["name"] == "別 & 曲(3)"
    tabs.activate(copied)
    volume(two, 0.2)
    assert source.editor.song["volume"] == 0.35 and other.read_bytes() == content
    path = tmp_path / "copy" / "copy.rmm.json"
    monkeypatch.setattr(FolderDialog, "exec", lambda _: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(FolderDialog, "path", path)
    assert copied.save() and stored(path)["name"] == "別 & 曲(1)"
    assert not load_tones(path, load_song(path))[1] and other.read_bytes() == content


def test_when_a_song_can_be_duplicated(window):
    """新しいままの曲と、上限まで開いている間は選べない。保存済みの曲は、未保存の変更がなくてもよい。"""
    action, tabs = window.duplicate_action, window._tabs
    assert not window._session.editor.dirty and action.isEnabled()
    tabs.create()
    assert not action.isEnabled() and not tabs.duplicate()
    volume(window, 0.33)
    assert action.isEnabled()
    while tabs.count() < MAXIMUM_SONGS:
        assert action.isEnabled()
        action.trigger()
    assert not action.isEnabled() and not tabs.duplicate()
    # 表示していない曲を閉じて空きができても、選べるようになる
    assert tabs.close_song(tabs.sessions[0]) and action.isEnabled()


# ---- 保存 ----


def test_save_only_the_shown_song(two, song, other):
    volume(two, 0.4)
    two._tabs.step(1)
    volume(two, 0.3)
    two.save_action.trigger()
    assert stored(song)["volume"] == 0.3 and stored(other)["volume"] != 0.4
    assert [text.endswith("*") for text in labels(two)] == [False, True]


def test_save_all(two, song, other, tmp_path, monkeypatch):
    revision = stored(song)["revision"]
    volume(two, 0.4)
    two._tabs.create()
    volume(two, 0.2)
    monkeypatch.setattr(FolderDialog, "exec", lambda _: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(FolderDialog, "path", tmp_path / "new" / "new.rmm.json")
    two.open(song)
    two.save_all_action.trigger()
    assert stored(other)["volume"] == 0.4 and stored(tmp_path / "new" / "new.rmm.json")
    # 変えていない曲は保存せず、表示中の曲も変えない
    assert stored(song)["revision"] == revision and two._session.path == song
    assert not two._tabs.unsaved and "2 曲" in two._notice.text()
    two.save_all_action.trigger()
    assert "ありません" in two._notice.text()


def test_save_all_continues_after_a_cancel(two, other, monkeypatch):
    two._tabs.create()
    volume(two, 0.2)
    two._tabs.moveTab(2, 0)
    two.open(other)
    volume(two, 0.4)
    monkeypatch.setattr(FolderDialog, "exec", lambda _: QDialog.DialogCode.Rejected)
    two.save_all_action.trigger()
    assert stored(other)["volume"] == 0.4 and len(two._tabs.unsaved) == 1
    assert "保存していない曲: 「新しい曲」" in two._notice.text()


def test_closing_the_window_asks_for_each_song(two, monkeypatch):
    volume(two, 0.4)
    two._tabs.step(1)
    volume(two, 0.3)
    asked = answer(monkeypatch, Choice.DISCARD, Choice.LATER)
    assert not two.close() and two.isVisible()
    # 取りやめたら、破棄と答えた曲も残す
    assert [session for session, _ in asked] == two._tabs.sessions
    assert len(two._tabs.unsaved) == 2


def test_recover_every_song(two, song, other, monkeypatch):
    """異常終了の後、開いていた曲の控えを、それぞれのタブに復旧できる。"""
    volume(two, 0.4)
    two._tabs.step(1)
    volume(two, 0.3)
    for session in two._tabs.sessions:
        session._write_backup()
        session._recovery._writer.join()
        # 異常終了と同じく、控えを残してロックだけを解く
        session._recovery.finish()
    asked = answer(monkeypatch, Choice.RESTORE, Choice.RESTORE)
    revived = MainWindow()
    revived._disk_timer.stop()
    revived.recover()
    assert len(asked) == 2
    values = {item.path: item.editor.song["volume"] for item in revived._tabs.sessions}
    assert values == {song: 0.3, other: 0.4} and len(revived._tabs.unsaved) == 2
    revived._tabs.discard_all()
    revived.close()
    assert not list((settings_folder() / "recovery").glob("*.recovery.json"))


# ---- 外部の更新 ----


def test_update_of_another_tab(two, song):
    """表示していない曲の更新も読み直し、切り替えたときに変わった音符を示す。"""
    two._tabs.step(1)
    two._tabs.step(1)
    identifier = stored(song)["tracks"][0]["notes"][0]["id"]

    def louder(document):
        document["tracks"][0]["notes"][0]["velocity"] = 11

    change(song, louder)
    two._check_disk()
    assert stored(song)["name"] in two._notice.text() and not two._state.highlighted
    two._tabs.step(1)
    assert two._session.path == song and two._state.highlighted == {identifier}
    assert two._state.song["tracks"][0]["notes"][0]["velocity"] == 11


def test_conflict_of_another_tab_waits(two, song, monkeypatch):
    two._tabs.step(1)
    volume(two, 0.3)
    two._tabs.step(1)
    change(song, lambda document: document.update(name="外部の名前"))
    asked = answer(monkeypatch, Choice.LOAD)
    two._check_disk()
    assert not asked
    two._tabs.step(1)
    two._check_disk()
    assert len(asked) == 1 and two._state.song["name"] == "外部の名前"


def test_ai_work_waits_for_every_song(two, song, other):
    volume(two, 0.4)
    two._tabs.step(1)
    marks = work._any_unsaved
    assert marks()
    two._tabs.close_song(two._session)
    assert marks() and two._start_request._unsaved()
    assert two._start_request._save() and stored(other)["volume"] == 0.4
    assert not marks()


# ---- コピーと貼り付け ----


def files(path):
    return sorted(item.name for item in (path.parent / "tones").iterdir())


def test_paste_track_uses_the_same_tone(two, song):
    state = two._state
    source = state.track
    QTest.keyClick(two, Qt.Key.Key_C, CONTROL | SHIFT)
    two._tabs.step(1)
    count, tones = len(state.song["tracks"]), state.song["tones"]
    QTest.keyClick(two, Qt.Key.Key_V, CONTROL | SHIFT)
    pasted = state.track
    assert len(state.song["tracks"]) == count + 1 and state.song["tones"] == tones
    assert pasted["id"] != source["id"] and pasted["tone"] == source["tone"]
    assert pasted["name"] == f"{source['name']} のコピー"

    def plain(track):
        return [{k: v for k, v in note.items() if k != "id"} for note in track["notes"]]

    assert plain(pasted) == plain(source)
    two._session.undo()
    assert len(state.song["tracks"]) == count and not two._session.editor.dirty


def test_paste_tracks_into_a_new_song(two, song, other, tmp_path, monkeypatch):
    """足りない音色も加える。保存するまで、どのファイルも変えない。"""
    state = two._state
    before = {path: (path.read_bytes(), files(path)) for path in (song, other)}
    tracks = state.song["tracks"]
    drum = next(track for track in tracks if track["type"] == "drum")
    names = state.tone_names
    two._tabs.create()
    new = two._session
    for source in (tracks[0], drum):
        two.open(other)
        state.select_track(source["id"])
        two._tracks.copy()
        two._tabs.activate(new)
        two._tracks.paste()
        assert state.track["type"] == source["type"]
        assert len(state.track["notes"]) == len(source["notes"])
    used = [tracks[0]["tone"], *(key["tone"] for key in drum["keys"])]
    shown = set(state.tone_names.values())
    assert {names[name] for name in used} <= shown
    assert {entry["id"] for entry in state.song["tones"]} == set(state.content.tones)
    assert before == {path: (path.read_bytes(), files(path)) for path in (song, other)}
    # 元の曲を閉じても、そのまま使えて保存できる
    for session in two._tabs.sessions[:2]:
        assert two._tabs.close_song(session)
    path = tmp_path / "new" / "new.rmm.json"
    assert not path.parent.exists()
    monkeypatch.setattr(FolderDialog, "exec", lambda _: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(FolderDialog, "path", path)
    assert new.save()
    tones, warnings = load_tones(path, load_song(path))
    assert not warnings and len(tones) == len(state.song["tones"])


def test_same_id_with_another_sound(two):
    """ID が同じでも音が違えば、別の ID で加え、貼り付けたトラックだけに使う。"""
    state = two._state
    name = state.track["tone"]
    assert two._tones._free_name(name) != name
    two._tracks.copy()
    two._tabs.step(1)
    assert two._session.set_tone(name, load_presets("PSG")[0].path)
    original = state.content.tones[name]
    two._tracks.paste()
    added = state.track["tone"]
    assert added == f"{name}_2" and state.content.tones[name] is original
    assert state.content.tones[added].entry["file"].startswith(f"{added}-")


def test_copy_and_paste_tone(two, other):
    state, panel = two._state, two._tones
    before = files(other)
    preset = load_presets("PSG")[5]
    two._tabs.step(1)
    panel.register_preset(preset)
    row = len(state.song["tones"]) - 1
    name = state.song["tones"][row]["id"]
    two.edit([{"op": "set_tone_name", "id": name, "name": "自分の音"}])
    panel._table.selectRow(row)
    panel.copy()
    # 同じ曲では、登録済みと知らせる
    panel.paste()
    assert "登録済み" in two._notice.text() and len(state.song["tones"]) == row + 1
    two._tabs.step(1)
    count = len(state.song["tones"])
    panel.paste()
    assert len(state.song["tones"]) == count + 1 and state.tone_names[name] == "自分の音"
    assert files(other) == before and two._session.editor.dirty
    two._session.undo()
    assert len(state.song["tones"]) == count
    two._session.redo()
    two.save_action.trigger()
    assert len(files(other)) == len(before) + 1


def test_paste_an_unreadable_tone(two, song, other):
    """ファイルを読めない音色を使うトラックは、同じ音色のある曲にだけ貼り付けられる。"""
    state = two._state
    entry = next(e for e in state.song["tones"] if e["id"] == state.track["tone"])
    (other.parent / "tones" / entry["file"]).unlink()
    wait(lambda: two._check_disk() or entry["id"] not in state.content.tones)
    two._tracks.copy()
    two._tabs.step(1)
    count = len(state.song["tracks"])
    two._tracks.paste()
    assert len(state.song["tracks"]) == count + 1
    two._tabs.create()
    two._tracks.paste()
    assert len(state.song["tracks"]) == 1 and "読めない" in two._notice.text()


def test_menus(window):
    """コピーするまでは、貼り付けを選べない。"""

    def enabled(menu):
        return {action.text(): action.isEnabled() for action in menu.actions()}

    tracks, tones = window._tracks, window._tones
    assert not enabled(tracks._menu())["貼り付け"] and not enabled(tones._menu(True))["貼り付け"]
    tracks.paste()
    assert "ありません" in window._notice.text()
    tracks.copy()
    tones._table.selectRow(0)
    tones.copy()
    assert enabled(tracks._menu())["貼り付け"]
    assert enabled(tones._menu(False)) == {"貼り付け": True}


def test_cut_from_the_menus(window):
    """一覧のメニューの「切り取り」は、貼り付けられる形で残してから削除する。"""

    def items(menu):
        return {action.text(): action for action in menu.actions()}

    state, tracks, tones = window._state, window._tracks, window._tones
    source, count = state.track, len(state.song["tracks"])
    menu = items(tracks._menu())
    assert "削除" not in menu
    menu["切り取り"].trigger()
    assert len(state.song["tracks"]) == count - 1
    tracks.paste()
    assert len(state.song["tracks"]) == count
    assert (state.track["name"], state.track["tone"]) == (source["name"], source["tone"])

    # 使用中の音色は切り取れず、前にコピーした内容も変えない
    used = next(n for n, t in enumerate(state.song["tones"]) if t["id"] == source["tone"])
    tones._table.selectRow(used)
    menu = items(tones._menu(True))
    assert "削除" not in menu
    menu["切り取り"].trigger()
    assert state.clipboard.tone is None and "変更できません" in window._notice.text()
    # 使っていない音色は切り取れ、貼り付けると戻る
    assert state.apply([{"op": "remove_track", "id": state.track["id"]}])
    tones._table.selectRow(used)
    items(tones._menu(True))["切り取り"].trigger()
    names = [tone["id"] for tone in state.song["tones"]]
    assert source["tone"] not in names
    tones.paste()
    assert [tone["id"] for tone in state.song["tones"]] == [*names, source["tone"]]


def test_pasted_track_extends_the_fixed_end(two):
    """コピー先の曲末を超えるトラックを貼り付けると、曲末も延びる。"""
    state, panel = two._state, two._tracks
    source = max(state.song["tracks"], key=lambda track: track["notes"][-1]["start"])
    last = max(note["start"] + note["length"] for note in source["notes"])
    state.select_track(source["id"])
    panel.copy()
    two._tabs.step(1)
    names = [note["id"] for track in state.song["tracks"] for note in track["notes"]]
    assert state.apply([
        {"op": "remove_notes", "ids": names},
        {"op": "set", "path": "loop_start", "value": None},
        {"op": "set", "path": "length", "value": 1920},
    ])  # fmt: skip
    count = len(state.song["tracks"])
    panel.paste()
    assert len(state.song["tracks"]) == count + 1
    assert state.song["length"] == state.meters.bar_end(last)
