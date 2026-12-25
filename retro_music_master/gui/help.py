"""ヘルプ。ソフトウェアの情報を示す。動作は documents/06-GUI.md に示す。"""

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from retro_music_master.gui.tips import describe
from retro_music_master.software import Software

_ICON = Path(__file__).with_name("icon.png")
_ICON_SIZE = 96


def open_page(path: Path) -> bool:
    """HTML を、OS の既定のブラウザで開く。開けたかどうかを返す。"""
    return path.is_file() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def open_folder(path: Path) -> bool:
    """フォルダを、OS の標準の画面で開く。開けたかどうかを返す。"""
    return path.is_dir() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class AboutDialog(QDialog):
    """名称、版、制作者、ライセンスを示す。"""

    def __init__(self, parent: QWidget, software: Software) -> None:
        super().__init__(parent)
        self._software = software
        self.setWindowTitle("このソフトウェアについて")
        icon = QLabel()
        icon.setPixmap(_enlarged_icon(self.devicePixelRatioF()))
        name = QLabel(software.name)
        name.setStyleSheet("font-size: 26px; font-weight: bold;")
        version = QLabel(f"Version {software.version}")
        version.setStyleSheet("font-size: 14px;")
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        table = QGridLayout()
        table.setHorizontalSpacing(24)
        table.setVerticalSpacing(8)
        table.setColumnStretch(1, 1)
        rows = (("制作", software.author), ("ライセンス", software.license))
        for row, (title, value) in enumerate(rows):
            table.addWidget(QLabel(title), row, 0)
            table.addWidget(QLabel(value), row, 1)
        rights = QLabel(software.copyright)
        rights.setEnabled(False)
        for label in (name, version, rights):
            # 情報のファイルの文字列を、書式として解釈させない
            label.setTextFormat(Qt.TextFormat.PlainText)

        information = QVBoxLayout()
        information.setSpacing(4)
        information.addWidget(name)
        information.addWidget(version)
        information.addSpacing(10)
        information.addWidget(line)
        information.addSpacing(10)
        information.addLayout(table)
        information.addSpacing(14)
        information.addWidget(rights)
        information.addStretch()
        whole = QHBoxLayout()
        whole.setSpacing(28)
        whole.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        whole.addLayout(information, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        self.license_button = buttons.addButton(
            "ライセンス全文", QDialogButtonBox.ButtonRole.ActionRole
        )
        self.license_button.setAutoDefault(False)
        self.license_button.clicked.connect(
            lambda: LicenseDialog(self, self._software).exec()
        )
        buttons.accepted.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 26, 28, 20)
        layout.setSpacing(24)
        layout.addLayout(whole)
        layout.addWidget(buttons)
        # 大きさを変えても表示する内容は増えないため、固定する
        layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetFixedSize)
        describe(self)


class LicenseDialog(QDialog):
    """ライセンス文を、言語ごとのタブで示す。"""

    def __init__(self, parent: QWidget, software: Software) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{software.license} ライセンス")
        self.tabs = QTabWidget()
        for label, path in software.license_files:
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                text = f"ライセンス文を読み込めません。\n{path}"
            view = QPlainTextEdit(text)
            view.setReadOnly(True)
            self.tabs.addTab(view, label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs)
        layout.addWidget(buttons)
        self.resize(680, 520)
        describe(self)


def _enlarged_icon(ratio: float) -> QPixmap:
    # 元の絵の画素をぼかさずに拡大する
    size = round(_ICON_SIZE * ratio)
    image = QPixmap(str(_ICON)).scaled(size, size)
    image.setDevicePixelRatio(ratio)
    return image
