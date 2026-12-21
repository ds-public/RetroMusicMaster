"""導入の処理と、同梱する合成エンジンを確かめる。"""

import importlib.util
import shutil
from pathlib import Path

import pytest
import retro_synth

ROOT = Path(__file__).resolve().parents[2]
VENDOR = ROOT / "vendor"

_spec = importlib.util.spec_from_file_location("setup_env", ROOT / "tools/setup_env.py")
setup_env = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(setup_env)


@pytest.fixture
def vendor(tmp_path):
    return Path(shutil.copytree(VENDOR, tmp_path / "vendor"))


def test_bundled_engine_is_installed():
    wheel = setup_env.find_engine(VENDOR)
    assert wheel.name.split("-")[1] == retro_synth.__version__


def test_modified_engine_is_rejected(vendor):
    wheel = next(vendor.glob("*.whl"))
    wheel.write_bytes(wheel.read_bytes() + b"\0")
    with pytest.raises(setup_env.SetupError, match="ハッシュ"):
        setup_env.find_engine(vendor)


def test_missing_or_duplicate_engine_is_rejected(vendor):
    wheel = next(vendor.glob("*.whl"))
    shutil.copy(wheel, vendor / "retro_synth-9.9.9-py3-none-any.whl")
    with pytest.raises(setup_env.SetupError, match="2個"):
        setup_env.find_engine(vendor)
    for path in vendor.glob("*.whl"):
        path.unlink()
    with pytest.raises(setup_env.SetupError, match="0個"):
        setup_env.find_engine(vendor)


@pytest.mark.parametrize("content", [None, "broken"])
def test_unreadable_hash_is_rejected(vendor, content):
    sums = vendor / "SHA256SUMS"
    sums.unlink()
    if content is not None:
        sums.write_text(content, encoding="ascii")
    with pytest.raises(setup_env.SetupError):
        setup_env.find_engine(vendor)


REQUIREMENTS = [*sorted(ROOT.glob("requirements*.txt")), ROOT / "ai_temporary/requirements-dev.txt"]


@pytest.mark.parametrize("path", REQUIREMENTS, ids=lambda p: p.name)
def test_requirements_declare_encoding(path):
    # 宣言がないと、日本語環境の pip はファイルを UTF-8 として読まない
    assert path.read_text("utf-8").splitlines()[0] == "# -*- coding: utf-8 -*-"


@pytest.mark.parametrize(
    ("failed", "expected", "message"),
    [
        ("requirements.txt", 1, "必須ライブラリを導入できませんでした"),
        ("requirements-ogg.txt", 0, "soundfile を利用できません"),
    ],
)
def test_only_required_libraries_stop_setup(monkeypatch, capfd, failed, expected, message):
    monkeypatch.setattr(setup_env.sys, "argv", ["setup_env.py"])
    monkeypatch.setattr(setup_env, "_prepare_environment", lambda: None)
    monkeypatch.setattr(setup_env, "_pip_install", lambda *arguments: failed not in arguments)
    monkeypatch.setattr(setup_env, "_succeeds", lambda code: True)
    # 実際の標準出力と同じく、表示の設定を変えられるものに差し替える
    with open(1, "w", encoding="utf-8", closefd=False) as stdout:
        monkeypatch.setattr(setup_env.sys, "stdout", stdout)
        assert setup_env.main() == expected
        stdout.flush()
    assert message in capfd.readouterr().out
