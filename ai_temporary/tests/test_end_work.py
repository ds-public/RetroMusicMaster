"""AI の応答の終了時に、フックから画面の操作を戻す処理を確かめる。"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from retro_music_master import work
from retro_music_master.issues import FileError, Issue
from retro_music_master.work import State

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "end_work.py"
WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="バッチファイルを使う")


def hooks(name):
    """設定にある {イベント: (コマンド, 制限時間)} を返す。"""
    document = json.loads((ROOT / name).read_text(encoding="utf-8"))
    found = {}
    for event, groups in document["hooks"].items():
        (hook,) = [hook for group in groups for hook in group["hooks"]]
        found[event] = hook["command"], hook["timeout"]
    return found


CLAUDE = hooks(".claude/settings.json")


def git_bash():
    git = shutil.which("git")
    for folder in Path(git).resolve().parents if git else ():
        if (folder / "bin" / "bash.exe").is_file():
            return str(folder / "bin" / "bash.exe")
    pytest.skip("Git Bash がない")


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """利用者が開いている画面に影響しないよう、両方のツールの作業状態を試験用の場所に置く。"""
    monkeypatch.setenv("RSM_WORK_FOLDER", str(tmp_path / "sound"))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return Path(os.environ[work.FOLDER_VARIABLE])


@pytest.fixture
def script(folder, monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("end_work", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "SOUND", tmp_path / "none")
    return module


def log(folder):
    return (folder / "end_work.log").read_text(encoding="utf-8").splitlines()


def check(result, folder, caller):
    assert result.returncode == 0, result.stderr
    # AI のアプリが、結果として読むことがある
    assert result.stdout == b""
    assert work.read().state is State.IDLE
    assert f" {caller} RetroMusicMaster OK" in log(folder)[0]


@WINDOWS
@pytest.mark.parametrize("event", CLAUDE)
def test_claude_hooks(folder, monkeypatch, tmp_path, event):
    """別のフォルダで作業していても戻す。"""
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(ROOT))
    command, timeout = CLAUDE[event]
    work.begin("作曲中")
    result = subprocess.run(
        [git_bash(), "-c", command], cwd=tmp_path, input=b"{}", capture_output=True, timeout=timeout
    )
    check(result, folder, f"claude {event}")


def test_events():
    """応答の終了、API のエラーによる中断、セッションの終了を扱う。"""
    assert set(CLAUDE) == {"Stop", "StopFailure", "SessionEnd"}


def test_failure_is_recorded(script, folder, monkeypatch, capsys):
    """失敗を隠さず記録する。AI に続けさせる意味になる 2 は返さない。"""

    def fail():
        raise FileError([Issue("write_failed", "作業の状態を記録できません")])

    monkeypatch.setattr(work, "end", fail)
    assert script.main(["claude", "Stop"]) == 1
    assert "claude Stop RetroMusicMaster" in log(folder)[-1] and "記録できません" in log(folder)[-1]
    captured = capsys.readouterr()
    assert captured.out == "" and "記録できません" in captured.err


def test_sound_failure_does_not_stop_the_music(script, folder, monkeypatch):
    """RetroSoundMaster を戻せなくても、こちらの操作は戻す。"""
    command = [sys.executable, "-c", "print('broken'); raise SystemExit(4)"]
    monkeypatch.setattr(
        script, "start_sound", lambda: subprocess.Popen(command, stdout=subprocess.PIPE)
    )
    work.begin("作曲中")
    assert script.main(["claude", "Stop"]) == 1
    assert work.read().state is State.IDLE
    assert "RetroMusicMaster OK" in log(folder)[0]
    assert "RetroSoundMaster 終了コード 4 broken" in log(folder)[1]


def test_log_keeps_the_newest(script, folder):
    for number in range(script.MAXIMUM_LINES + 5):
        script.main(["claude", str(number)])
    lines = log(folder)
    assert len(lines) == script.MAXIMUM_LINES and f"claude {number} " in lines[-1]
