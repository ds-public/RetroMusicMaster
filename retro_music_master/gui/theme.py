"""明るい配色と暗い配色の切り替え。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

_SCHEMES = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}


def apply_theme(name: str) -> None:
    """配色を変える。light と dark のほかは、Windows の設定に従う。"""
    QApplication.styleHints().setColorScheme(_SCHEMES.get(name, Qt.ColorScheme.Unknown))


def is_dark() -> bool:
    return QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def unsaved_style() -> str:
    """未保存の印に使う、今の背景で読みやすい文字色を返す。"""
    return f"color: {'#f0a63a' if is_dark() else '#b86a00'};"


def notice_style() -> str:
    """操作バーの下の知らせに使う、目立つが、まぶしくない色を返す。"""
    back, text = ("#4a3a12", "#ffe2a0") if is_dark() else ("#ffe8b3", "#3d2c00")
    return f"background: {back}; color: {text}; padding: 6px; border-radius: 4px;"
