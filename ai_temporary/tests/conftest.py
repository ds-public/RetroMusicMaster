"""試験で共通に使う準備。"""

import io
import json
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from retro_music_master.cli.main import main

FIELD = Path(__file__).resolve().parents[2] / "Samples" / "field"


@pytest.fixture(scope="session", autouse=True)
def isolated_session(tmp_path_factory):
    """試験の後始末で遅れて閉じる画面も、利用者の設定に書かないようにする。"""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("RMM_SYSTEM", str(tmp_path_factory.mktemp("session") / ".system"))
        yield


@pytest.fixture(autouse=True)
def work_folder(tmp_path_factory, monkeypatch):
    """利用者が開いている画面を、試験のコマンドでロックしないようにする。"""
    folder = tmp_path_factory.mktemp("work")
    monkeypatch.setenv("RMM_WORK_FOLDER", str(folder))
    return folder


@pytest.fixture(autouse=True)
def isolated_system(tmp_path_factory, monkeypatch):
    """利用者の設定を読み書きしない。"""
    monkeypatch.setenv("RMM_SYSTEM", str(tmp_path_factory.mktemp("system") / ".system"))


@pytest.fixture
def run(capfdbinary, monkeypatch, tmp_path):
    """一時フォルダの中でコマンドを実行し、終了コードと結果を返す。"""
    monkeypatch.chdir(tmp_path)

    def execute(*arguments, stdin=b""):
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(stdin)))
        code = main(list(arguments))
        document = json.loads(capfdbinary.readouterr().out.decode("utf-8"))
        assert document["ok"] == (code == 0)
        return code, document

    return execute


# 画面の部品は、画面の試験だけが読み込む


@pytest.fixture(scope="session")
def application():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def song(tmp_path):
    folder = tmp_path / "field"
    shutil.copytree(FIELD, folder)
    return folder / "field.rmm.json"


@pytest.fixture
def window(application, song, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox

    from retro_music_master.gui.main_window import MainWindow
    from retro_music_master.gui.session import Session

    monkeypatch.setenv("RMM_SYSTEM", str(tmp_path / "settings" / "RetroMusicMaster"))
    result = MainWindow()
    # 試験では音を鳴らさない
    monkeypatch.setattr(result._device, "open", lambda: None)
    monkeypatch.setattr(result._device, "poll", lambda: True)
    # 予期しない確認で、試験が止まらないようにする
    monkeypatch.setattr(QMessageBox, "exec", lambda box: pytest.fail(box.text()))
    # 外部の更新は、試験が決めた時点で調べる
    result._disk_timer.stop()
    result.show()
    # 試験用の画面は狭いため、音符を操作できる大きさに広げる
    result.resize(1400, 860)
    # キー操作は、使用中の窓だけが受け取る
    result.activateWindow()
    assert QTest.qWaitForWindowActive(result)
    assert result.open(song)
    yield result
    assert result._engine.failure is None
    # 試験のダブルクリックは、押したままの状態を次の試験に残すことがある
    if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
        QTest.mouseRelease(result, Qt.MouseButton.LeftButton)
    # 未保存の変更は、尋ねずに破棄する
    monkeypatch.setattr(Session, "confirm_leaving", lambda _: True)
    result.close()
