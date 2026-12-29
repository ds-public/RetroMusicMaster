"""ショートカット用のアイコン。"""

import struct
from pathlib import Path

from PySide6.QtGui import QImage

ICON = Path(__file__).resolve().parents[2] / "retro_music_master/gui/icon.png"


def test_shortcut_icon_matches():
    """.ico は、アプリのアイコンと同じ絵で、大きく表示しても粗くならない寸法を持つ。

    PNG を変えたら、TileMapMaster の ai_temporary/tools/make_icon.py に PNG を渡して作り直す。
    """
    data = ICON.with_suffix(".ico").read_bytes()
    images = {}
    for index in range(struct.unpack_from("<H", data, 4)[0]):
        size, start = struct.unpack_from("<II", data, 6 + index * 16 + 8)
        image = QImage.fromData(data[start:start + size]).convertToFormat(QImage.Format.Format_RGBA8888)
        images[image.width()] = image
    assert sorted(images) == [16, 24, 32, 48, 64, 96, 128, 256]
    source = QImage(str(ICON)).convertToFormat(QImage.Format.Format_RGBA8888)
    for size in (32, 64, 256):
        scale = size // source.width()
        assert all(images[size].pixel(x, y) == source.pixel(x // scale, y // scale) for y in range(size) for x in range(size)), size
