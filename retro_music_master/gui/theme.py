"""明るい配色と暗い配色の切り替え。"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

_SCHEMES = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}


def apply_theme(name: str) -> None:
    """配色を変える。light と dark のほかは、Windows の設定に従う。"""
    QApplication.styleHints().setColorScheme(_SCHEMES.get(name, Qt.ColorScheme.Unknown))
    keep_accent()


def keep_accent() -> None:
    """窓が前面にない間も、チェックや選択した行の強調色を見せる。

    暗い配色の Windows では、前面にない窓の強調色が背景と同じ色になる。起動した直後に
    前面へ出なかった場合など、チェックの下地が消えて、印が見えなくなる。
    """
    # 前の配色で決めた色を残さないよう、標準の配色に戻してから調べる
    QApplication.setPalette(QPalette())
    if not is_dark():
        return
    palette, groups = QApplication.palette(), QPalette.ColorGroup
    roles = QPalette.ColorRole
    for role in (roles.Accent, roles.Highlight, roles.HighlightedText):
        palette.setColor(groups.Inactive, role, palette.color(groups.Active, role))
    QApplication.setPalette(palette)


def is_dark() -> bool:
    return QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def unsaved_style() -> str:
    """未保存の印に使う、今の背景で読みやすい文字色を返す。"""
    return f"color: {'#f0a63a' if is_dark() else '#b86a00'};"


def notice_style() -> str:
    """操作バーの下の知らせに使う、目立つが、まぶしくない色を返す。"""
    back, text = ("#4a3a12", "#ffe2a0") if is_dark() else ("#ffe8b3", "#3d2c00")
    return f"background: {back}; color: {text}; padding: 6px; border-radius: 4px;"
