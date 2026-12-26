"""画面の試験で共通に使う操作。"""

import json
import time

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

NONE = Qt.KeyboardModifier.NoModifier
LEFT = Qt.MouseButton.LeftButton
RIGHT = Qt.MouseButton.RightButton


def wait(condition, seconds=20):
    limit = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < limit, "時間内に終わらない"
        QApplication.processEvents()
        time.sleep(0.002)


def change(path, edit):
    document = json.loads(path.read_text(encoding="utf-8"))
    edit(document)
    document["revision"] += 1
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")


def drag(widget, start, end, modifiers=NONE):
    y = widget.height() // 4
    QTest.mousePress(widget, LEFT, modifiers, QPoint(round(start), y))
    QTest.mouseMove(widget, QPoint(round((start + end) / 2), y))
    QTest.mouseMove(widget, QPoint(round(end), y))
    QTest.mouseRelease(widget, LEFT, modifiers, QPoint(round(end), y))
