"""値を入力する小さなダイアログ。"""

import re
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from retro_music_master.gui.qt_dialogs import FileDialog
from retro_music_master.gui.state import State
from retro_music_master.gui.tips import (
    BROWSE,
    EFFECTS,
    FOLDER,
    FOLDER_OK,
    KEY_CELLS,
    KEYS,
    METER,
    PLAY,
    SONG,
    describe,
    named,
)
from retro_music_master.song.document import Track
from retro_music_master.song.fields import (
    SONG_FIELDS,
    TEMPO_FIELDS,
    TRACK_FIELDS,
    UNITS,
    Field,
    Number,
)
from retro_music_master.song.folder import SONG_EXTENSION
from retro_music_master.song.paths import locate
from retro_music_master.song.pitch import HIGHEST_NOTE, LOWEST_NOTE, note_name

_TEMPO = TEMPO_FIELDS["bpm"]
# 値を変えてから、試聴に反映するまでの時間（ミリ秒）
_PREVIEW_DELAY = 150
_WATCH_INTERVAL = 100
_UNSAFE = re.compile(r'[\x00-\x1f<>:"/\\|?*]')


def ask_tempo(parent: QWidget, place: str, value: float) -> float | None:
    assert isinstance(_TEMPO, Number)
    label = f"{place} からのテンポ（BPM）"
    limits = (_TEMPO.minimum, _TEMPO.maximum, _TEMPO.digits)
    bpm, accepted = QInputDialog.getDouble(parent, "テンポ", label, value, *limits)
    return bpm if accepted else None


def ask_meter(parent: QWidget, place: str, beats: int, unit: int) -> tuple[int, int] | None:
    dialog = _Form(parent, "拍子")
    count = QSpinBox(minimum=1, maximum=32, value=beats)
    units = QComboBox()
    for value in UNITS:
        units.addItem(str(value), value)
    units.setCurrentIndex(units.findData(unit))
    dialog.form.addRow(QLabel(f"{place} からの拍子"))
    dialog.form.addRow("1小節の拍の数", count)
    dialog.form.addRow("1拍の音符", units)
    describe(dialog, special=((count, METER["count"]), (units, METER["units"])))
    return (count.value(), units.currentData()) if dialog.run() else None


def ask_memo(parent: QWidget, title: str, text: str) -> str | None:
    memo, accepted = QInputDialog.getMultiLineText(parent, title, "メモ", text)
    return memo if accepted else None


class LiveDialog(QDialog):
    """変えた値を、確定する前に試聴へ反映するダイアログ。取り消すと、元の音に戻す。"""

    def __init__(self, parent: QWidget, state: State, title: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self._state = state
        self._play = QPushButton("▶ 試聴", autoDefault=False)
        self._play.clicked.connect(self._toggle_play)
        self._playing = False
        # 曲の終わりで止まった場合に、ボタンの表記を戻す
        self._watcher = QTimer(self, interval=_WATCH_INTERVAL)
        self._watcher.timeout.connect(self._check_end)
        self._problem = QLabel()
        self._problem.setWordWrap(True)
        self._problem.setStyleSheet("color: #e5484d;")
        # 値を続けて変えている間は、反映を待つ
        self._timer = QTimer(self, singleShot=True, interval=_PREVIEW_DELAY)
        self._timer.timeout.connect(self._preview)

    def operations(self) -> list[dict[str, Any]]:
        """変わった項目だけを変える操作を返す。"""
        raise NotImplementedError

    def done(self, result: int) -> None:
        self._timer.stop()
        self._watcher.stop()
        # 確定した場合は、編集が改めて反映する
        self._state.preview([])
        super().done(result)

    def _watch(self, *fields: QSpinBox | QDoubleSpinBox) -> None:
        for field in fields:
            field.valueChanged.connect(lambda _: self._timer.start())

    def _preview(self) -> None:
        self._problem.setText(self._state.preview(self.operations()))

    def _toggle_play(self) -> None:
        paused = self._playing
        self._playing = self._state.toggle_play()
        if self._playing:
            self._watcher.start()
            self._play.setText("■ 停止")
        else:
            # 再生機器を使えずに始められなかった場合は、元の表記のままにする
            self._watcher.stop()
            if paused:
                self._play.setText("▶ 再開")

    def _check_end(self) -> None:
        if not self._state.is_playing():
            self._playing = False
            self._watcher.stop()
            self._play.setText("▶ 試聴")


def _number(field: Field, value: float, step: float = 0.05, unit: str = "") -> QSpinBox | QDoubleSpinBox:
    """範囲を定義に合わせた、数値の欄を返す。"""
    assert isinstance(field, Number)
    box = QSpinBox() if field.integer else QDoubleSpinBox(decimals=3)
    box.setRange(field.minimum, field.maximum)  # type: ignore[arg-type]
    box.setSingleStep(step)  # type: ignore[arg-type]
    box.setSuffix(unit)
    box.setValue(value)  # type: ignore[arg-type]
    return box


def _value(box: QSpinBox | QDoubleSpinBox) -> float:
    value = box.value()
    return round(value, 4) if isinstance(value, float) else value


class ExpressionDialog(LiveDialog):
    """トラックの効果へ送る量と、ビブラートの設定。"""

    def __init__(self, parent: QWidget, state: State, track: Track) -> None:
        super().__init__(parent, state, f"表現の設定 - {track['name']}")
        self._track = track
        definitions = TRACK_FIELDS[track["type"]]
        self.fields: dict[str, QSpinBox | QDoubleSpinBox] = {}
        form = QFormLayout(self)
        form.addRow(QLabel("効果へ送る量（0 は掛けない、1 が最大）"))
        rows = [("echo", "エコー", 0.05, ""), ("reverb", "リバーブ", 0.05, ""), ("chorus", "コーラス", 0.05, "")]
        vibrato = [("vibrato_rate", "速さ", 0.1, " Hz"), ("vibrato_delay", "揺れ始めるまで", 0.05, " 秒")]
        for number, (name, label, step, unit) in enumerate(rows + vibrato):
            if name not in definitions:
                continue
            if number == len(rows):
                form.addRow(QLabel("ビブラート（深さは、変化の編集欄の「ビブラート」で描く）"))
            self.fields[name] = _number(definitions[name], track[name], step, unit)
            form.addRow(label, self.fields[name])
        self._watch(*self.fields.values())
        form.addRow(QLabel("効果の長さなどは、「曲の設定」で変えます。"))
        form.addRow(self._play)
        form.addRow(self._problem)
        form.addRow(_buttons(self))
        special = [(box, EFFECTS[name]) for name, box in self.fields.items()]
        describe(self, special=(*special, (self._play, PLAY)))

    def operations(self) -> list[dict[str, Any]]:
        return [
            {"op": "set", "path": f"{self._track['id']}.{name}", "value": _value(box)}
            for name, box in self.fields.items()
            if _value(box) != self._track[name]
        ]


class SongDialog(LiveDialog):
    """曲全体の設定。values は、変わった項目だけを返す。"""

    def __init__(self, parent: QWidget, state: State) -> None:
        super().__init__(parent, state, "曲の設定")
        self._song, self._meters = state.song, state.meters
        self.name = QLineEdit(state.song["name"])
        self.memo = QPlainTextEdit(state.song["memo"])
        self.memo.setTabChangesFocus(True)
        self.volume = QDoubleSpinBox(minimum=0, maximum=1, singleStep=0.05, decimals=3)
        self.volume.setValue(state.song["volume"])
        self.automatic = QCheckBox("最後の音符が終わる小節の末尾にする")
        self.automatic.setChecked(state.song["length"] is None)
        self.length = QLineEdit(state.meters.text(state.end))
        self.length.setDisabled(self.automatic.isChecked())
        self.automatic.toggled.connect(self.length.setDisabled)
        self.maximum = _number(
            SONG_FIELDS["maximum_minutes"], state.song["maximum_minutes"], 1, " 分"
        )
        form = QFormLayout(self)
        form.addRow("曲名", self.name)
        form.addRow("メモ", self.memo)
        form.addRow("全体音量", self.volume)
        form.addRow("曲末", self.automatic)
        form.addRow("曲末の位置（小節:拍:tick）", self.length)
        form.addRow("最大時間", self.maximum)
        form.addRow(QLabel("効果（トラックごとの掛かり具合は、トラックの「表現の設定」で変えます）"))
        self.effects: dict[str, QSpinBox | QDoubleSpinBox] = {}
        for path, label, step, unit in (
            ("echo_settings.time", "エコーの間隔", 30, " tick"),
            ("echo_settings.feedback", "エコーの残り方", 0.05, ""),
            ("echo_settings.repeats", "エコーの回数", 1, " 回"),
            ("reverb_settings.time", "リバーブの長さ", 0.1, " 秒"),
            ("reverb_settings.brightness", "リバーブの明るさ", 0.05, ""),
            ("chorus_settings.rate", "コーラスの速さ", 0.1, " Hz"),
            ("chorus_settings.depth", "コーラスの幅", 0.5, " ミリ秒"),
        ):
            place = locate(state.song, path)
            assert place.field
            self.effects[path] = _number(place.field, place.value, step, unit)
            form.addRow(label, self.effects[path])
        self._watch(self.volume, *self.effects.values())
        form.addRow(self._play)
        form.addRow(self._problem)
        form.addRow(_buttons(self))
        special = [(box, EFFECTS[path]) for path, box in self.effects.items()]
        describe(self, special=(*named(self, SONG), *special, (self._play, PLAY)))

    def operations(self) -> list[dict[str, Any]]:
        return [{"op": "set", "path": path, "value": value} for path, value in self.values().items()]

    def _preview(self) -> None:
        # 入力の途中の曲名、曲末、最大時間は、音に反映しない
        names = {"volume", *self.effects}
        changed = [item for item in self.operations() if item["path"] in names]
        self._problem.setText(self._state.preview(changed))

    def values(self) -> dict[str, Any]:
        length = None if self.automatic.isChecked() else self.length.text()
        if length == self._meters.text(self._song["length"] or 0) and self._song["length"]:
            length = self._song["length"]
        values = {
            "name": self.name.text(),
            "memo": self.memo.toPlainText(),
            "volume": round(self.volume.value(), 4),
            "length": length,
            "maximum_minutes": self.maximum.value(),
        }
        changed = {name: value for name, value in values.items() if value != self._song[name]}
        for path, box in self.effects.items():
            if _value(box) != locate(self._song, path).value:
                changed[path] = _value(box)
        return changed


class FolderDialog(QDialog):
    """新しい曲フォルダの場所と曲名。"""

    def __init__(self, parent: QWidget, title: str, name: str, folder: Path) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.name = QLineEdit(name)
        self.parent_folder = QLineEdit(str(folder))
        self.folder_name = QLineEdit(safe_name(name))
        browse = QPushButton("参照…")
        browse.clicked.connect(self._browse)
        line = QHBoxLayout()
        line.addWidget(self.parent_folder, 1)
        line.addWidget(browse)
        self._result = QLabel()
        self._result.setWordWrap(True)
        self._result.setMinimumWidth(460)
        # フォルダ名を自分で変えるまでは、曲名に合わせる
        self.name.textEdited.connect(self._follow)
        for field in (self.name, self.parent_folder, self.folder_name):
            field.textChanged.connect(self._show)
        form = QFormLayout(self)
        form.addRow("曲名", self.name)
        form.addRow("保存先", line)
        form.addRow("曲フォルダ名", self.folder_name)
        form.addRow("作るファイル", self._result)
        self._buttons = _buttons(self)
        form.addRow(self._buttons)
        accept = self._buttons.button(QDialogButtonBox.StandardButton.Ok)
        describe(self, special=(*named(self, FOLDER), (browse, BROWSE), (accept, FOLDER_OK)))
        self._show()

    @property
    def path(self) -> Path:
        name = self.folder_name.text().strip()
        return Path(self.parent_folder.text()) / name / f"{name}{SONG_EXTENSION}"

    def _browse(self) -> None:
        folder = FileDialog.getExistingDirectory(self, "保存先", self.parent_folder.text())
        if folder:
            self.parent_folder.setText(folder)

    def _follow(self, name: str) -> None:
        if not self.folder_name.isModified():
            self.folder_name.setText(safe_name(name))

    def _show(self) -> None:
        name = self.folder_name.text().strip()
        valid = bool(name) and name == safe_name(name) and bool(self.name.text().strip())
        self._result.setText(str(self.path) if valid else "曲名か、曲フォルダ名が使えません")
        self._buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(valid)


class KeysDialog(QDialog):
    """ドラムの鍵の割り当て。"""

    def __init__(self, parent: QWidget, track: Track, tones: dict[str, str]) -> None:
        """tones は、音色 ID ごとの表示名とする。"""
        super().__init__(parent)
        self.setWindowTitle(f"鍵の割り当て - {track['name']}")
        self.resize(520, 420)
        self._tones = tones
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(("鍵", "音色", "鳴らす音高", "音量"))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._used = {note["pitch"] for note in track["notes"]}
        for key in track["keys"]:
            self._add(key)
        add, remove = QPushButton("鍵を追加"), QPushButton("選択した鍵を削除")
        add.clicked.connect(self.add_key)
        remove.clicked.connect(self._remove)
        line = QHBoxLayout()
        line.addWidget(add)
        line.addWidget(remove)
        line.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.table)
        layout.addLayout(line)
        layout.addWidget(_buttons(self))
        describe(self, KEYS)

    def values(self) -> list[dict[str, Any]]:
        rows = []
        for row in range(self.table.rowCount()):
            key, tone, pitch, volume = (self.table.cellWidget(row, n) for n in range(4))
            rows.append(
                {
                    "key": key.currentData(),
                    "tone": tone.currentData(),
                    "pitch": pitch.currentData(),
                    "volume": round(volume.value(), 4),
                }
            )
        return rows

    def add_key(self) -> None:
        """まだ割り当てのない鍵を、C2 から順に探して加える。"""
        used = {row["key"] for row in self.values()}
        order = [*range(36, HIGHEST_NOTE + 1), *range(LOWEST_NOTE, 36)]
        free = next((key for key in order if key not in used), None)
        if free is not None and self._tones:
            self._add({"key": free, "tone": next(iter(self._tones)), "pitch": 69, "volume": 1})
            self.table.selectRow(self.table.rowCount() - 1)

    def _add(self, key: dict[str, Any]) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        tones = QComboBox()
        for name, label in self._tones.items():
            tones.addItem(label, name)
        tones.setCurrentIndex(tones.findData(key["tone"]))
        volume = QDoubleSpinBox(minimum=0, maximum=1, singleStep=0.05, decimals=3)
        volume.setValue(key["volume"])
        cells = (pitch_box(key["key"]), tones, pitch_box(key["pitch"]), volume)
        for column, widget in enumerate(cells):
            self.table.setCellWidget(row, column, widget)
        describe(self.table, special=zip(cells, KEY_CELLS, strict=True))

    def _remove(self) -> None:
        for row in sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(row)


def file_filter(label: str, extension: str) -> str:
    """ファイルを選ぶ画面の、種類の指定を作る。Qt は、半角の括弧の中だけを種類として読む。"""
    return f"{label} (*{extension})"


def pitch_box(value: int) -> QComboBox:
    """音名とノート番号で選ぶ欄を返す。"""
    box = QComboBox()
    for pitch in range(HIGHEST_NOTE, LOWEST_NOTE - 1, -1):
        box.addItem(f"{note_name(pitch)}（{pitch}）", pitch)
    box.setCurrentIndex(box.findData(value))
    return box


def safe_name(name: str) -> str:
    """曲名から、フォルダとファイルに使える名前を作る。"""
    return _UNSAFE.sub("_", name).strip().rstrip(". ")[:60]


class _Form(QDialog):
    def __init__(self, parent: QWidget, title: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.form = QFormLayout()
        layout = QVBoxLayout(self)
        layout.addLayout(self.form)
        layout.addWidget(_buttons(self))

    def run(self) -> bool:
        return self.exec() == QDialog.DialogCode.Accepted


def _buttons(dialog: QDialog) -> QDialogButtonBox:
    kinds = QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    buttons = QDialogButtonBox(kinds, Qt.Orientation.Horizontal)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons
