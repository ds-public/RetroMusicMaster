"""ツールのフォルダの外に、情報を残さないことを確認する。"""

import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

# Windows の部品は、画面を開くまで、選んだ名前を返さない。開かずに調べるため、画面を出さない描画を使う
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFileDialog
from shiboken6 import delete
from retro_music_master import storage, system_folder
from retro_music_master.gui import qt_dialogs, settings
from retro_music_master.song import folder


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "retro_music_master"
WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="Windows のレジストリを使う")


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


def test_default_place(monkeypatch):
    monkeypatch.delenv(system_folder.VARIABLE)
    assert system_folder.system_folder() == ROOT / ".system"
    if (ROOT / ".git").exists():
        command = ["git", "check-ignore", ".system/Settings.ini"]
        assert subprocess.run(command, cwd=ROOT, capture_output=True).returncode == 0


def test_source_leaves_nothing_outside():
    """利用者のフォルダやレジストリに書く機能を、直接使わない。以前の保存先を調べる処理だけを例外とする。"""
    for path in SOURCE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert path.name == "qt_dialogs.py" or not re.search(r"\bQ(File|Color|Font)Dialog\b", text), path
        assert path.name in ("qt_dialogs.py", "preferences.py") or not re.search(r"\bQSettings\(", text), path
        assert not re.search(r"gettempdir|mkdtemp|QStandardPaths|expanduser|TemporaryDirectory\((prefix|\))", text), path


@pytest.fixture
def records():
    before = qt_dialogs.read_registry()
    yield before
    qt_dialogs.restore_registry(before)


@WINDOWS
def test_file_dialogs_leave_nothing(application, tmp_path, monkeypatch, records):
    file = tmp_path / "a.json"
    file.write_text("{}")
    # 何もしなければ Qt が書くことを確かめる。書かなくなれば、この処理は要らない
    plain = QFileDialog(None, "", str(tmp_path))
    plain.setOption(QFileDialog.Option.DontUseNativeDialog)
    delete(plain)
    assert qt_dialogs.read_registry() != records
    qt_dialogs.restore_registry(records)

    def choose(dialog):
        dialog.show()
        dialog.selectFile(str(file))
        return 1

    dialog = qt_dialogs.FileDialog
    monkeypatch.setattr(QFileDialog, "exec", choose)
    options = QFileDialog.Option.DontUseNativeDialog
    name, _ = dialog.getOpenFileName(None, "", str(tmp_path), "JSON (*.json)", options=options)
    names, _ = dialog.getOpenFileNames(None, "", str(tmp_path), "JSON (*.json)", options=options)
    assert Path(name) == file and [Path(item) for item in names] == [file]
    seen = []

    def cancel(opened):
        seen.append((Path(opened.directory().path()), Path(opened.selectedFiles()[0]).name if opened.selectedFiles() else ""))
        return 0

    monkeypatch.setattr(QFileDialog, "exec", cancel)
    # 場所を省くと、前に選んだ場所から始める
    assert dialog.getOpenFileName(None, "", "", "*.json") == ("", "") and seen[-1][0] == tmp_path
    assert dialog.getSaveFileName(None, "", "New.json", "*.json") == ("", "") and seen[-1] == (tmp_path, "New.json")
    place = tmp_path.parent
    assert dialog.getSaveFileName(None, "", str(place / "b.json"), "*.json") == ("", "") and seen[-1] == (place, "b.json")
    assert dialog.getExistingDirectory(None, "", str(place)) == "" and seen[-1][0] == place
    assert qt_dialogs.read_registry() == records


@WINDOWS
def test_registry_is_restored_exactly(monkeypatch):
    import winreg

    path = "Software\\RetroMusicMasterTest"
    monkeypatch.setattr(qt_dialogs, "QT_KEY", path)
    try:
        with qt_dialogs.untouched():
            winreg.CreateKey(winreg.HKEY_CURRENT_USER, path + "\\A\\B").Close()
        assert qt_dialogs.read_registry() == {}
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path + "\\A") as key:
            winreg.SetValueEx(key, "list", 0, winreg.REG_MULTI_SZ, ["x", "y"])
            winreg.SetValueEx(key, "raw", 0, winreg.REG_BINARY, b"\0\1")
            before = qt_dialogs.read_registry()
            with qt_dialogs.untouched():
                winreg.SetValueEx(key, "list", 0, winreg.REG_SZ, "z")
                winreg.DeleteValue(key, "raw")
                winreg.SetValueEx(key, "new", 0, winreg.REG_DWORD, 1)
            assert qt_dialogs.read_registry() == before
    finally:
        qt_dialogs.restore_registry({})


def test_former_settings_and_backups_are_moved(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    recovery = old / "recovery"
    recovery.mkdir(parents=True)
    (old / "settings.json").write_text("1")
    for name in ("a", "b", "c"):
        (recovery / f"{name}.recovery.json").write_text(name)
        (recovery / f"{name}.recovery.json.lock").touch()
    (new / "recovery").mkdir(parents=True)
    (new / "recovery" / "c.recovery.json").write_text("別の控え")
    with open(recovery / "b.recovery.json.lock", "r+b") as used:
        assert storage.try_lock(used)
        settings.move_former(old, new)
        storage.unlock(used)
    # 使用中の控えと、同じ名前がある控えは、失わないように残す
    assert (new / "settings.json").read_text() == "1" and not (old / "settings.json").exists()
    assert (new / "recovery" / "a.recovery.json").read_text() == "a"
    assert (new / "recovery" / "c.recovery.json").read_text() == "別の控え"
    assert {path.name for path in recovery.glob("*.json")} == {"b.recovery.json", "c.recovery.json"}
    (new / "recovery" / "c.recovery.json").unlink()
    settings.move_former(old, new)
    assert len(list((new / "recovery").iterdir())) == 3 and not old.exists()


def test_song_lock_is_removed(tmp_path):
    inside, clashes, done = [], [], []
    song = tmp_path / "song" / "song.rmm.json"

    def work():
        for _ in range(12):
            with folder._locked(song):
                inside.append(1)
                clashes.extend([1] * (len(inside) > 1))
                assert len(list((system_folder.system_folder() / "locks").iterdir())) == 1
                inside.pop()
            done.append(1)

    with ThreadPoolExecutor(4) as pool:
        for result in [pool.submit(work) for _ in range(4)]:
            result.result()
    assert len(done) == 48 and not clashes
    assert not list((system_folder.system_folder() / "locks").iterdir())
