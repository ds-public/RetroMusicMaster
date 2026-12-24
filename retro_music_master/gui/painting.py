"""自前で描く部品に共通する色と処理。"""

import numpy as np
from numpy.typing import NDArray
from PySide6.QtGui import QColor, QImage, QPainter, QPalette
from PySide6.QtWidgets import QWidget

from retro_music_master.gui.state import KEYS, State
from retro_music_master.song.pitch import HIGHEST_NOTE

# 色の見え方の違いがあっても区別しやすいよう、明るさも変えて並べる
_HUES = (
    (210, 170, 125), (28, 200, 125), (150, 150, 95), (330, 150, 140),
    (265, 130, 145), (48, 200, 105), (185, 180, 100), (0, 160, 120),
)  # fmt: skip
BLACK_KEYS = (1, 3, 6, 8, 10)


def track_color(index: int) -> QColor:
    """トラックごとの色を返す。"""
    return QColor.fromHsl(*_HUES[index % len(_HUES)])


def drum_color(state: State) -> QColor:
    """同時編集のドラムのトラックの色を返す。"""
    names = [track["id"] for track in state.song["tracks"]]
    return track_color(names.index(state.drum_id))


def base_color(widget: QWidget) -> QColor:
    return widget.palette().color(QPalette.ColorRole.Base)


def text_color(widget: QWidget, strength: float = 1.0) -> QColor:
    """明るい画面と暗い画面の両方で見える、文字や目盛りの色を返す。"""
    color = widget.palette().color(QPalette.ColorRole.Text)
    color.setAlphaF(strength)
    return color


def shade_color(widget: QWidget, strength: float) -> QColor:
    """使えない範囲を示す影の色を返す。暗い画面でも、周りより暗くする。"""
    if base_color(widget).lightness() > 127:
        return text_color(widget, strength)
    color = QColor("black")
    color.setAlphaF(min(strength * 2, 1.0))
    return color


def accent_color(widget: QWidget, strength: float = 1.0) -> QColor:
    color = widget.palette().color(QPalette.ColorRole.Highlight)
    color.setAlphaF(strength)
    return color


def playhead_color(widget: QWidget) -> QColor:
    return QColor("#e5484d" if base_color(widget).lightness() > 127 else "#ff6b6f")


def begin(widget: QWidget) -> QPainter:
    """背景を塗った状態で描き始める。"""
    painter = QPainter(widget)
    painter.fillRect(widget.rect(), base_color(widget))
    return painter


class NoteLayers:
    """鍵ごとに1行の表へ、トラックの音符を順に重ねる。

    音符を1つずつ描くより大幅に速く、数万の音符でも滑らかに動かせる。画面の高さへは、
    すべて重ねた後に一度だけ広げる。
    """

    def __init__(self, width: int) -> None:
        self._width = width
        self._colors = np.zeros((KEYS, width), np.uint32)

    def add(
        self,
        starts: NDArray[np.float64],
        ends: NDArray[np.float64],
        pitches: NDArray[np.int64],
        color: QColor,
    ) -> None:
        """左右の端を画素で指定した音符を重ねる。

        続けて並ぶ音符がつながって見えないよう、2画素以上ある音符は右端を1画素空ける。
        """
        width = self._width
        left = np.clip(np.floor(starts), -1, width).astype(np.int64)
        right = np.clip(np.floor(ends), -1, width + 1).astype(np.int64)
        right = np.clip(np.where(right - left >= 2, right - 1, left + 1), 0, width)
        left = np.maximum(left, 0)
        shown = right > left
        if not shown.any():
            return
        left, right, rows = left[shown], right[shown], HIGHEST_NOTE - pitches[shown]
        # 音符のある行だけを計算する
        top, bottom = int(rows.min()), int(rows.max()) + 1
        size = (bottom - top) * (width + 1)
        base = (rows - top) * (width + 1)
        marks = np.bincount(base + left, minlength=size) - np.bincount(base + right, minlength=size)
        # 行ごとの合計は 0 になるため、全体を続けて足してよい
        covered = np.cumsum(marks).reshape(-1, width + 1)[:, :width] > 0
        np.copyto(self._colors[top:bottom], _premultiplied(color), where=covered)

    def image(self, rows: NDArray[np.int64], ratio: float) -> QImage:
        """画像にする。rows には、画像の行ごとの鍵の行（描かない行は -1）を渡す。"""
        pixels = np.zeros((len(rows), self._width), np.uint32)
        visible = rows >= 0
        pixels[visible] = self._colors[rows[visible]]
        size = (self._width, len(rows), self._width * 4)
        image = QImage(pixels.data, *size, QImage.Format.Format_ARGB32_Premultiplied)
        # 元の配列がなくなっても使えるように複製する
        image = image.copy()
        image.setDevicePixelRatio(ratio)
        return image


def _premultiplied(color: QColor) -> int:
    alpha = color.alpha()
    red, green, blue = (
        value * alpha // 255 for value in (color.red(), color.green(), color.blue())
    )
    return alpha << 24 | red << 16 | green << 8 | blue
