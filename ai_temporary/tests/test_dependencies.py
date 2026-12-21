"""部品の依存の向きを確かめる。規則は documents/09-Environment.md に示す。"""

import ast
import subprocess
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "src/retro_music_master"
# 前の部品は、後ろの部品を読み込まない
LAYERS = ("song", "synthesis", "output")
FRONT_ENDS = ("cli", "gui")
DEVICE_LIBRARIES = {"PySide6", "sounddevice"}


def imported_modules(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{path}: 相対的な読み込みは使わない"
            yield node.module
            yield from (f"{node.module}.{alias.name}" for alias in node.names)


def test_layers_do_not_load_upper_parts():
    for index, layer in enumerate(LAYERS):
        upper = {f"retro_music_master.{name}" for name in (*LAYERS[index + 1 :], *FRONT_ENDS)}
        for path in (PACKAGE / layer).rglob("*.py"):
            for module in imported_modules(path):
                assert ".".join(module.split(".")[:2]) not in upper, path
                assert module.split(".")[0] not in DEVICE_LIBRARIES, path


def test_command_does_not_load_optional_parts():
    code = (
        "import sys, retro_music_master.cli.main;"
        "print(sorted({'PySide6', 'sounddevice', 'soundfile'} & set(sys.modules)))"
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    assert completed.stdout.strip() == "[]"
