"""左側のトラック一覧と音色一覧。"""

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QModelIndex, QObject, QPoint, QPointF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QKeyEvent, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QSpinBox,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from retro_music_master.gui.clipboard import free_track_id, new_tone, place_track, registered
from retro_music_master.gui.dialogs import ExpressionDialog, KeysDialog, ask_memo, file_filter
from retro_music_master.gui.painting import track_color
from retro_music_master.gui.patterns import PatternChoice, PatternDialog
from retro_music_master.gui.qt_dialogs import FileDialog
from retro_music_master.gui.state import State
from retro_music_master.gui.tips import MODE, TONES, TRACKS, describe
from retro_music_master.issues import IssueError
from retro_music_master.song.document import Track, find
from retro_music_master.song.folder import Tone, import_tone, same_sound
from retro_music_master.song.presets import Preset, load_presets
from retro_music_master.song.samples import DRUM_KEYS, load_samples
from retro_music_master.song.tone import TONE_EXTENSION, tone_name

_TRACK_COLUMNS = ("名前", "消音", "単独", "音色", "発音数", "音量", "定位", "MIDI")
# 列ごとの、トラックの項目名
_TRACK_FIELDS = {0: "name", 3: "tone", 4: "mode", 5: "volume", 6: "pan", 7: "midi_program"}
_MODES = {"poly": "和音", "mono": "単音"}
_TONE_COLUMNS = ("音色", "試聴", "使用", "音源")
_SOURCES = {
    "psg": "PSG・SSG",
    "opl2": "OPL2 風 FM",
    "opl3": "OPL3 風 FM",
    "opn": "OPN・OPM 風 FM",
    "dx7": "DX7 風 FM",
    "wavetable": "波形メモリ",
    "additive": "加算合成",
    "pcm": "PCM",
}
# 一覧から選べるプリセット音色のフォルダと、メニューに名前を示す音源
_PRESET_SOURCES = {"PSG": "psg", "FM": "opn", "PCM": "pcm"}


# トラックの色とチェックマークを描く大きさ
_ICON = 17


class _TrackDelegate(QStyledItemDelegate):
    """一覧の中で、項目に合った欄を使って値を変える。"""

    def __init__(self, panel: "TrackPanel") -> None:
        super().__init__(panel)
        self._panel = panel

    def createEditor(
        self, parent: QWidget, _option: QStyleOptionViewItem, index: QModelIndex
    ) -> QWidget | None:
        track, name = self._target(index)
        if name not in track:
            # ドラムには、音色と MIDI の音色番号がない
            return None
        if name == "name":
            return QLineEdit(parent)
        if name in ("tone", "mode"):
            box = QComboBox(parent)
            if name == "mode":
                for value, label in _MODES.items():
                    box.addItem(label, value)
            else:
                for tone, label in self._panel.state.tone_names.items():
                    box.addItem(label, tone)
            # 選んだ時点で反映する
            box.activated.connect(lambda: self._finish(box))
            return box
        if name == "midi_program":
            return QSpinBox(parent, minimum=1, maximum=128)
        low = -1 if name == "pan" else 0
        return QDoubleSpinBox(parent, minimum=low, maximum=1, singleStep=0.05, decimals=3)

    def setEditorData(self, editor: QWidget, index: QModelIndex) -> None:
        track, name = self._target(index)
        value = track[name]
        if isinstance(editor, QLineEdit):
            editor.setText(value)
        elif isinstance(editor, QComboBox):
            editor.setCurrentIndex(editor.findData(value))
            editor.showPopup()
        elif isinstance(editor, QSpinBox | QDoubleSpinBox):
            editor.setValue(value)

    def setModelData(self, editor: QWidget, _model: object, index: QModelIndex) -> None:
        track, name = self._target(index)
        if isinstance(editor, QLineEdit):
            value: Any = editor.text()
        elif isinstance(editor, QComboBox):
            value = editor.currentData()
        elif isinstance(editor, QSpinBox | QDoubleSpinBox):
            value = editor.value()
            value = round(value, 4) if isinstance(value, float) else value
        if value != track[name]:
            self._panel.set_value(track, name, value)

    def updateEditorGeometry(
        self, editor: QWidget, option: QStyleOptionViewItem, _index: QModelIndex
    ) -> None:
        area = option.rect
        # 列が狭くても、値と増減のボタンが見えるようにする
        area.setWidth(max(area.width(), editor.sizeHint().width()))
        editor.setGeometry(area)

    def _finish(self, editor: QWidget) -> None:
        self.commitData.emit(editor)
        self.closeEditor.emit(editor)

    def _target(self, index: QModelIndex) -> tuple[Track, str]:
        return self._panel.state.song["tracks"][index.row()], _TRACK_FIELDS[index.column()]


class _TrackTable(QTableWidget):
    """行を上下にドラッグして、順番を変えられる一覧。"""

    # 動かす行と、動かした後の行
    moved = Signal(int, int)
    # 左ボタンで行を押す直前と、動かさずに離したとき
    pressing = Signal(int)
    tapped = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        # 押した行と、その位置。動かし始めるまでは、入る位置を None とする
        self._pressed: tuple[int, QPoint] | None = None
        self._target: int | None = None
        # 入る位置を示す線。行の中のボタンに隠れないよう、描かずに部品を重ねる
        self._line = QFrame(self.viewport())
        self._line.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._line.setStyleSheet("background: palette(highlight);")
        self._line.hide()
        # 端の近くで止めている間も、隠れた行へ送り続ける
        self._scroller = QTimer(self, interval=80)
        self._scroller.timeout.connect(self._scroll)
        self._place = QPoint()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.cancel()
        place = event.position().toPoint()
        row = self.rowAt(place.y()) if event.button() == Qt.MouseButton.LeftButton else -1
        self.pressing.emit(row)
        super().mousePressEvent(event)
        if row >= 0:
            self._pressed = row, place

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not event.buttons() & Qt.MouseButton.LeftButton:
            super().mouseMoveEvent(event)
            return
        # 標準の動作では、通った行へ選択が移ってしまうため、呼ばない
        if self._pressed is None:
            return
        self._place = event.position().toPoint()
        distance = abs(self._place.y() - self._pressed[1].y())
        if self._target is None and distance < QApplication.startDragDistance():
            return
        if not self._scroller.isActive():
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            self._scroller.start()
        self._show_target()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        pressed, target = self._pressed, self._target
        if event.button() == Qt.MouseButton.LeftButton:
            self.cancel()
        super().mouseReleaseEvent(event)
        if event.button() != Qt.MouseButton.LeftButton or not pressed:
            return
        row, place = pressed
        distance = (event.position().toPoint() - place).manhattanLength()
        if target is None and distance < QApplication.startDragDistance():
            self.tapped.emit(row)
        elif target is not None and target != row:
            self.moved.emit(row, target)

    def cancel(self) -> bool:
        """ドラッグをやめる。動かしている途中だったかを返す。"""
        dragging = self._target is not None
        self._pressed = self._target = None
        self._scroller.stop()
        self._line.hide()
        self.viewport().unsetCursor()
        return dragging

    def _show_target(self) -> None:
        """行の中央を境に入る位置を決め、線で示す。"""
        assert self._pressed
        row, count = self._pressed[0], self.rowCount()
        y = self._place.y()
        gap = sum(
            self.rowViewportPosition(number) + self.rowHeight(number) / 2 < y
            for number in range(count)
        )
        self._target = gap - 1 if gap > row else gap
        edge = self.rowViewportPosition(gap) if gap < count else (
            self.rowViewportPosition(count - 1) + self.rowHeight(count - 1)
        )
        height = self.viewport().height()
        self._line.setGeometry(0, min(max(edge - 1, 0), height - 3), self.viewport().width(), 3)
        # 離しても順番が変わらない位置では、線を示さない
        self._line.setVisible(self._target != row)
        self._line.raise_()

    def _scroll(self) -> None:
        y, height = self._place.y(), self.viewport().height()
        step = -1 if y < 10 else 1 if y > height - 10 else 0
        if step:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + step * bar.singleStep())
            self._show_target()


class TrackPanel(QWidget):
    """トラックの選択、消音、単独再生と、設定の編集。"""

    mode_changed = Signal(bool)
    # 単独で再生するトラック
    play_requested = Signal(str)
    # 音色一覧で選んでいる音色を返す。音色のトラックを加えるときに使う
    chosen_tone: Callable[[], str | None] = staticmethod(lambda: None)

    def __init__(self, state: State) -> None:
        super().__init__()
        self.state = state
        # 定番パターンの画面で、前回選んだもの
        self._pattern_choice = PatternChoice()
        self._table = _TrackTable()
        _prepare(self._table, _TRACK_COLUMNS)
        self._table.moved.connect(self._drop)
        self._table.pressing.connect(self._pressing)
        self._table.tapped.connect(self._tapped)
        # 押す前から操作の対象だったドラム。もう一度のクリックで、選択から外す
        self._again: str | None = None
        # 値を変えるダブルクリックでは外さないよう、続きのクリックを待つ
        self._releaser = QTimer(self, singleShot=True)
        self._releaser.timeout.connect(state.release_drum)
        self._table.setItemDelegate(_TrackDelegate(self))
        self._table.currentCellChanged.connect(self._select)
        self._table.cellDoubleClicked.connect(self._double_clicked)
        self._table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._table.customContextMenuRequested.connect(self._show_menu)
        add = _button("＋ 追加")
        menu = QMenu(add)
        menu.addAction("音色のトラック", lambda: self.add("tone"))
        menu.addAction("ドラムのトラック", lambda: self.add("drum"))
        menu.addSeparator()
        menu.addAction("定番パターン…", self.add_pattern)
        add.setMenu(menu)
        add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._buttons = (
            add,
            _button("複製", self.duplicate),
            _button("削除", self.remove),
            _button("▲", lambda: self.move(-1)),
            _button("▼", lambda: self.move(1)),
        )
        self.mode = QComboBox()
        self.mode.addItem("単一トラック", False)
        self.mode.addItem("音色＆ドラム", True)
        self.mode.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.mode.currentIndexChanged.connect(
            lambda: self.mode_changed.emit(self.mode.currentData())
        )
        _stack(self, "トラック", self._table, (self.mode, *self._buttons))
        self._table.setToolTip(
            "値をダブルクリックすると変えられます。上下にドラッグすると、順番を変えられます。"
            "右クリックで、ほかの設定を選べます。マウスを重ねて ↑ と ↓ を押すと、トラックを選べます"
        )
        state.song_changed.connect(self._fill)
        state.track_changed.connect(self._show_selected)
        state.mix_changed.connect(self._show_mix)
        self._fill()

    # ---- 選択 ----

    def set_mode(self, dual: bool) -> None:
        self.mode.setCurrentIndex(self.mode.findData(dual))

    def can_step(self, place: QPoint) -> bool:
        """画面上の位置が一覧の上にあり、選択を移せるトラックがあるかを返す。"""
        return len(self.state.song["tracks"]) > 1 and _covers(self._table, place)

    def step(self, direction: int) -> None:
        """上下のトラックを選ぶ。端の次は、反対の端とする。"""
        self._releaser.stop()
        names = [track["id"] for track in self.state.song["tracks"]]
        index = names.index(self.state.track_id)
        self.state.select_track(names[(index + direction) % len(names)])

    def _pressing(self, row: int) -> None:
        self._releaser.stop()
        state = self.state
        name = state.song["tracks"][row]["id"] if row >= 0 else None
        self._again = name if state.dual and name == state.drum_id == state.track_id else None

    def _tapped(self, row: int) -> None:
        if self._again and self._again == self.state.song["tracks"][row]["id"]:
            self._releaser.start(QApplication.doubleClickInterval())

    # ---- 編集 ----

    def set_value(self, track: Track, name: str, value: Any) -> None:
        path = f"{track['id']}.{name}"
        self.state.apply([{"op": "set", "path": path, "value": value}])

    def _same(self, name: str, sample: Tone) -> bool:
        entry = find(self.state.song["tones"], name)
        return same_sound(entry, self.state.content.tones.get(name), sample)

    def add(self, kind: str) -> None:
        """トラックを加えて選択する。合う音色がなければ、標準の音色も登録する。

        音色のトラックには、音色一覧で選んでいる音色か、なければ先頭の音色を割り当てる。
        """
        song = self.state.song
        registered = [tone["id"] for tone in song["tones"]]
        samples: list[Tone] = []
        name = self._free_name("drum" if kind == "drum" else "track")
        track: dict[str, Any] = {"id": name, "type": kind}
        if kind == "drum":
            track["name"] = "ドラム"
            samples = load_samples([key["tone"] for key in DRUM_KEYS])
            # 利用者が選んだ音色だけの曲には、標準の音色を加えない
            standard = [preset.name for preset in load_presets("Standard")]
            conflict = any(
                sample.entry["id"] in registered and not self._same(sample.entry["id"], sample)
                for sample in samples
            )
            known = any(
                self._same(name, sample) for sample in load_samples(standard) for name in registered
            )
            if conflict or (registered and not known):
                samples = []
        elif not registered:
            samples = load_samples(["lead"])
        if not samples and not registered:
            self.state.refused.emit("音色がありません。先に音色を登録してください。")
            return
        first = song["tones"][0]["id"] if registered else samples[0].entry["id"]
        if kind != "drum":
            track["name"] = f"トラック {len(song['tracks']) + 1}"
            track["tone"] = self.chosen_tone() or first
        else:
            track["keys"] = [dict(key) for key in DRUM_KEYS] if samples else [{"key": 36, "tone": first}]
        missing = [sample for sample in samples if sample.entry["id"] not in registered]
        if self.state.apply([{"op": "add_track", "track": track}], missing):
            self.state.select_track(name)
            if kind == "drum" and not samples:
                self.edit_keys()

    def add_pattern(self) -> None:
        """定番パターンを選んで加え、加えたトラックを選択する。"""
        dialog = PatternDialog(self, self.state, self._pattern_choice)
        while dialog.exec() == QDialog.DialogCode.Accepted:
            self._pattern_choice = dialog.choice()
            placed = dialog.place()
            # 断られた場合は、入力を残して直せるようにする
            if placed and self.state.apply(placed.operations, placed.tones):
                self.state.select_track(placed.track)
                return

    def duplicate(self) -> None:
        track = self.state.track
        if track is None:
            return
        name = free_track_id(self.state.song["tracks"], track["id"])
        notes = [{key: item for key, item in note.items() if key != "id"} for note in track["notes"]]
        copied = {**track, "id": name, "name": f"{track['name'][:190]} のコピー", "notes": notes}
        index = self.state.song["tracks"].index(track) + 2
        if self.state.apply([{"op": "add_track", "track": copied, "index": index}]):
            self.state.select_track(name)

    def copy(self) -> None:
        """選択したトラックを、使っている音色と一緒にコピーする。"""
        track = self.state.track
        if track is None:
            self.state.refused.emit("コピーするトラックがありません。")
            return
        self.state.clipboard.copy_track(self.state.content, track)

    def paste(self) -> None:
        """コピーしたトラックを、選択したトラックの下に加える。"""
        clip, tracks = self.state.clipboard.track, self.state.song["tracks"]
        if clip is None:
            self.state.refused.emit("コピーしたトラックがありません。")
            return
        try:
            track, tones = place_track(self.state.content, clip)
        except IssueError as error:
            self.state.refused.emit(str(error))
            return
        selected = self.state.track
        index = tracks.index(selected) + 2 if selected else len(tracks) + 1
        end = max((note["start"] + note["length"] for note in track["notes"]), default=0)
        operation = {"op": "add_track", "track": track, "index": index}
        if self.state.apply([operation, *self.state.lengthen(end)], tones):
            self.state.select_track(track["id"])

    def remove(self) -> bool:
        track = self.state.track
        if track is None:
            return False
        return self.state.apply([{"op": "remove_track", "id": track["id"]}]) is not None

    def cut(self) -> None:
        """コピーしてから削除する。削除できなければ、前にコピーした内容を残す。"""
        clipboard = self.state.clipboard
        before = clipboard.track
        self.copy()
        if not self.remove():
            clipboard.track = before

    def move(self, steps: int) -> None:
        """選択したトラックを steps だけ下へ動かす。端を越える場合は動かさない。"""
        if self.can_move(steps):
            track = self.state.track
            index = self.state.song["tracks"].index(track) + 1 + steps
            self.state.apply([{"op": "move_track", "id": track["id"], "index": index}])

    def can_move(self, steps: int) -> bool:
        track, tracks = self.state.track, self.state.song["tracks"]
        return track is not None and 0 <= tracks.index(track) + steps < len(tracks)

    def cancel(self) -> bool:
        """順番を変えるドラッグをやめる。途中でなければ偽を返す。"""
        return self._table.cancel()

    def edit_keys(self) -> None:
        track = self.state.track
        if track is None or track["type"] != "drum":
            return
        dialog = KeysDialog(self, track, self.state.tone_names)
        while dialog.exec() == QDialog.DialogCode.Accepted:
            # 断られた場合は、入力を残して直せるようにする
            path = f"{track['id']}.keys"
            values = dialog.values()
            if values == track["keys"]:
                return
            if self.state.apply([{"op": "set", "path": path, "value": values}]):
                return

    def edit_expression(self) -> None:
        track = self.state.track
        if track is None:
            return
        dialog = ExpressionDialog(self, self.state, track)
        while dialog.exec() == QDialog.DialogCode.Accepted:
            operations = dialog.operations()
            if not operations or self.state.apply(operations):
                return

    def edit_memo(self) -> None:
        track = self.state.track
        if track:
            memo = ask_memo(self, track["name"], track["memo"])
            if memo is not None and memo != track["memo"]:
                self.set_value(track, "memo", memo)

    def _free_name(self, base: str) -> str:
        names = {track["id"] for track in self.state.song["tracks"]}
        return next(f"{base}{n}" for n in range(1, 1000) if f"{base}{n}" not in names)

    def _double_clicked(self, row: int, column: int) -> None:
        self._releaser.stop()
        track = self.state.song["tracks"][row]
        if column == 3 and track["type"] == "drum":
            self.edit_keys()
        elif column in _TRACK_FIELDS:
            self._table.editItem(self._table.item(row, column))

    def _drop(self, row: int, target: int) -> None:
        self.state.select_track(self.state.song["tracks"][row]["id"])
        self.move(target - row)

    def _show_menu(self, position: QPoint) -> None:
        if self._table.itemAt(position) is None or self.state.track is None:
            # トラックのない曲にも貼り付けられるようにする
            menu = QMenu(self)
            self._add_paste(menu)
        else:
            menu = self._menu()
        menu.exec(self._table.viewport().mapToGlobal(position))

    def _add_paste(self, menu: QMenu) -> None:
        menu.addAction("貼り付け", self.paste).setEnabled(self.state.clipboard.track is not None)

    def _menu(self) -> QMenu:
        """選択したトラックのメニューを作る。"""
        menu = QMenu(self)
        if self.state.track["type"] == "drum":
            menu.addAction("鍵の割り当て…", self.edit_keys)
        menu.addAction("表現の設定…", self.edit_expression)
        menu.addAction("メモ…", self.edit_memo)
        menu.addSeparator()
        for text, steps in (("1つ上に移動", -1), ("1つ下に移動", 1)):
            action = menu.addAction(text, lambda steps=steps: self.move(steps))
            action.setEnabled(self.can_move(steps))
        menu.addSeparator()
        menu.addAction("コピー", self.copy)
        self._add_paste(menu)
        menu.addAction("複製", self.duplicate)
        menu.addAction("切り取り", self.cut)
        menu.addSeparator()
        track = self.state.track["id"]
        menu.addAction("単独で再生", lambda: self.play_requested.emit(track))
        return menu

    # ---- 表示 ----

    def _fill(self) -> None:
        tracks = self.state.song["tracks"]
        table = self._table
        # 曲が変わると行の番号も変わるため、途中のドラッグはやめる
        table.cancel()
        self._releaser.stop()
        table.blockSignals(True)
        table.setRowCount(len(tracks))
        for row, track in enumerate(tracks):
            drum = track["type"] == "drum"
            tone = f"{len(track['keys'])} 鍵のドラム" if drum else self.state.tone_names[track["tone"]]
            program = "10ch" if drum else str(track["midi_program"])
            values = (
                track["name"], "", "", tone, _MODES[track["mode"]], f"{track['volume']:g}",
                _pan(track["pan"]), program,
            )  # fmt: skip
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                table.setItem(row, column, item)
            if not drum:
                table.item(row, 3).setToolTip(f"{tone}\n音色 ID: {track['tone']}")
            memo = f"\n{track['memo']}" if track["memo"] else ""
            table.item(row, 0).setToolTip(f"{track['name']}（{track['id']}）{memo}")
            for column, text, setter in (
                (1, "消音", self.state.set_muted),
                (2, "単独", self.state.set_soloed),
            ):
                button = _button(text)
                button.setCheckable(True)
                button.toggled.connect(
                    lambda on, setter=setter, name=track["id"]: setter(name, on)
                )
                table.setCellWidget(row, column, button)
        table.blockSignals(False)
        _fit(table)
        self._show_selected()
        self._show_mix()
        for button in self._buttons[1:]:
            button.setEnabled(bool(tracks))
        describe(self, TRACKS, ((self.mode, MODE),))

    def _select(self, row: int, *_: int) -> None:
        tracks = self.state.song["tracks"]
        if 0 <= row < len(tracks):
            self.state.select_track(tracks[row]["id"])

    def _show_selected(self) -> None:
        names = [track["id"] for track in self.state.song["tracks"]]
        if self.state.track_id in names:
            self._table.blockSignals(True)
            self._table.selectRow(names.index(self.state.track_id))
            self._table.blockSignals(False)
        # 同時編集で選んだトラックは、操作の対象でなくても分かるよう、印を付ける
        checked = self.state.editable if self.state.dual else ()
        for row, name in enumerate(names):
            self._table.item(row, 0).setIcon(_track_icon(track_color(row), name in checked))

    def _show_mix(self) -> None:
        for row, track in enumerate(self.state.song["tracks"]):
            name = track["id"]
            for column, checked in (
                (1, name in self.state.muted),
                (2, name in self.state.soloed),
            ):
                button = self._table.cellWidget(row, column)
                button.blockSignals(True)
                button.setChecked(checked)
                button.blockSignals(False)
            item = self._table.item(row, 0)
            font = item.font()
            # 聞こえないトラックは、名前を取り消し線で示す
            font.setStrikeOut(not self.state.audible(name))
            item.setFont(font)


class PresetPopup(QFrame):
    """プリセット音色の一覧。行を選ぶと閉じ、♪ を押している間は登録せずに鳴らす。"""

    chosen = Signal(object)
    pressed = Signal(object)
    released = Signal()

    def __init__(self, presets: list[Preset], parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._presets = presets
        self._table = table = _table(("", ""))
        table.horizontalHeader().hide()
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 34)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        table.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        table.setMouseTracking(True)
        table.setRowCount(len(presets))
        for row, preset in enumerate(presets):
            button = _button("♪")
            button.pressed.connect(lambda preset=preset: self.pressed.emit(preset))
            button.released.connect(self.released)
            table.setCellWidget(row, 0, button)
            item = QTableWidgetItem(preset.title)
            item.setToolTip(preset.description)
            table.setItem(row, 1, item)
        table.cellEntered.connect(lambda row, _: table.selectRow(row))
        table.cellClicked.connect(lambda row, _: self._choose(row))
        table.installEventFilter(self)
        describe(table, TONES)
        if presets:
            table.selectRow(0)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.addWidget(table)
        table.setFrameShape(QFrame.Shape.NoFrame)
        longest = max((table.fontMetrics().horizontalAdvance(item.title) for item in presets), default=0)
        height = table.verticalHeader().defaultSectionSize() * min(len(presets), 18)
        self.resize(longest + 34 + 50, height + 4)

    def show_at(self, button: QWidget) -> None:
        """ボタンの下に開く。画面からはみ出す場合は内側へずらす。"""
        area = button.screen().availableGeometry()
        place = button.mapToGlobal(QPoint(0, button.height()))
        place.setX(max(area.left(), min(place.x(), area.right() - self.width())))
        place.setY(max(area.top(), min(place.y(), area.bottom() - self.height())))
        self.move(place)
        self.show()
        self._table.setFocus()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(event, QKeyEvent) and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._choose(self._table.currentRow())
                return True
        return super().eventFilter(watched, event)

    def _choose(self, row: int) -> None:
        if 0 <= row < len(self._presets):
            self.close()
            self.chosen.emit(self._presets[row])


class TonePanel(QWidget):
    """登録した音色の一覧。登録、差し替え、削除と、押している間の試聴ができる。"""

    pressed = Signal(str)
    # 登録していない音色の試聴
    auditioned = Signal(object)
    released = Signal()
    # 音色 ID とファイルを渡し、登録や差し替えを求める
    imported = Signal(str, Path)

    def __init__(self, state: State) -> None:
        super().__init__()
        self._state = state
        self._table = _table(_TONE_COLUMNS)
        self._table.cellDoubleClicked.connect(self._double_clicked)
        self._table.setToolTip(
            "名前をダブルクリックすると、表示名を変えられます。右クリックで、コピーと貼り付けを選べます。"
            "選んだ音色は、次に加える音色のトラックに割り当てます。"
            "マウスを重ねて ↑ と ↓ を押すと、音色を選べます"
        )
        self._table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._table.customContextMenuRequested.connect(self._show_menu)
        add = _button("＋ 登録")
        self._add = add
        menu = QMenu(add)
        for preset in load_presets("Standard"):
            text = f"{preset.label}　{preset.description}"
            menu.addAction(text, lambda preset=preset: self.register_sample(preset))
        menu.addSeparator()
        for group, source in _PRESET_SOURCES.items():
            menu.addAction(_SOURCES[source], lambda group=group: self.open_presets(group))
        menu.addAction("ファイルから選ぶ…", self.register)
        add.setMenu(menu)
        add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._buttons = (
            add,
            _button("名前…", self.rename),
            _button("差し替え…", self.replace),
            _button("削除", self.remove),
        )
        _stack(self, "音色", self._table, self._buttons)
        state.song_changed.connect(self._fill)
        self._fill()

    def register_sample(self, preset: Preset) -> None:
        # 標準の音色は、番号を付けずに示す
        self._register(preset.label, preset.path)

    def open_presets(self, group: str) -> PresetPopup | None:
        """プリセット音色の一覧を開く。"""
        presets = load_presets(group)
        if not presets:
            self._state.refused.emit("プリセット音色の索引を読めません。")
            return None
        popup = PresetPopup(presets, self)
        popup.chosen.connect(self.register_preset)
        popup.pressed.connect(self._audition)
        popup.released.connect(self.released)
        popup.show_at(self._add)
        return popup

    def register_preset(self, preset: Preset) -> None:
        self._register(preset.title, preset.path)

    def _audition(self, preset: Preset) -> None:
        try:
            self.auditioned.emit(import_tone(preset.name, preset.path))
        except IssueError as error:
            self._state.refused.emit(f"「{preset.title}」を使えません。{error}")

    def _register(self, label: str, path: Path) -> None:
        """同じ音色がなければ、確認なしで登録する。"""
        name = tone_name(path)
        try:
            tone = import_tone(name, path)
        except IssueError:
            # 読めない理由は、登録の処理が示す
            tone = None
        known = self._state.content.tones
        same = tone and next(
            (
                item
                for item in self._state.song["tones"]
                if same_sound(item, known.get(item["id"]), tone)
            ),
            None,
        )
        if same:
            self._state.refused.emit(f"「{label}」は「{self._state.tone_names[same['id']]}」として登録済みです。")
            return
        self.imported.emit(self._free_name(name), path)

    def register(self) -> None:
        names, _ = FileDialog.getOpenFileNames(
            self, "音色を登録", "", file_filter("音色", TONE_EXTENSION)
        )
        self.register_files([Path(name) for name in names])

    def register_files(self, paths: list[Path]) -> None:
        """ファイル名から作った ID を確かめて登録する。"""
        for path in paths:
            proposed = self._free_name(tone_name(path))
            label = f"{path.name} の音色 ID\n（英小文字で始まる英小文字、数字、_。登録済みなら差し替え）"
            name, accepted = QInputDialog.getText(self, "音色を登録", label, text=proposed)
            if not accepted:
                return
            self.imported.emit(name.strip(), path)

    def rename(self) -> None:
        """表示名を変える。空にすると、元の名前に戻す。"""
        name = self._selected()
        if name is None:
            return
        shown = self._state.tone_names[name]
        prompt = f"音色「{shown}」（ID: {name}）の表示名\n（空にすると、元の名前に戻します）"
        text, accepted = QInputDialog.getText(self, "音色の表示名", prompt, text=shown)
        label = text.strip() or None
        if accepted and label != shown:
            self._state.apply([{"op": "set_tone_name", "id": name, "name": label}])

    def _double_clicked(self, _row: int, column: int) -> None:
        if column == 0:
            self.rename()
        elif column > 1:
            self.replace()

    def replace(self) -> None:
        name = self._selected()
        if name:
            title = f"「{self._state.tone_names[name]}」を差し替え"
            path, _ = FileDialog.getOpenFileName(self, title, "", file_filter("音色", TONE_EXTENSION))
            if path:
                self.imported.emit(name, Path(path))

    def remove(self) -> bool:
        name = self._selected()
        if name is None:
            return False
        return self._state.apply([{"op": "remove_tone", "id": name}]) is not None

    def cut(self) -> None:
        """コピーしてから登録をやめる。使用中で断られた場合は、前にコピーした内容を残す。"""
        clipboard = self._state.clipboard
        before = clipboard.tone
        self.copy()
        if not self.remove():
            clipboard.tone = before

    def copy(self) -> None:
        name = self._selected()
        if name:
            self._state.clipboard.copy_tone(self._state.content, name)

    def paste(self) -> None:
        """コピーした音色を登録する。同じ音の音色があれば、加えない。"""
        clip, content = self._state.clipboard.tone, self._state.content
        if clip is None:
            self._state.refused.emit("コピーした音色がありません。")
            return
        same = registered(content, clip)
        if same:
            shown = self._state.tone_names[same]
            self._state.refused.emit(f"同じ音色が「{shown}」として登録済みです。")
            return
        try:
            tone = new_tone(clip, {entry["id"] for entry in content.song["tones"]})
        except IssueError as error:
            self._state.refused.emit(str(error))
            return
        if self._state.apply([], [tone]):
            self._table.selectRow(len(self._state.song["tones"]) - 1)

    def _show_menu(self, position: QPoint) -> None:
        on_tone = self._table.itemAt(position) is not None
        self._menu(on_tone).exec(self._table.viewport().mapToGlobal(position))

    def _menu(self, on_tone: bool) -> QMenu:
        """右クリックのメニューを作る。音色のない場所では、貼り付けだけにする。"""
        menu = QMenu(self)
        if on_tone:
            menu.addAction("コピー", self.copy)
        paste = menu.addAction("貼り付け", self.paste)
        paste.setEnabled(self._state.clipboard.tone is not None)
        if on_tone:
            menu.addSeparator()
            menu.addAction("名前…", self.rename)
            menu.addAction("差し替え…", self.replace)
            menu.addAction("切り取り", self.cut)
        return menu

    @property
    def current(self) -> str | None:
        """一覧で選んでいる音色の ID を返す。"""
        row, tones = self._table.currentRow(), self._state.song["tones"]
        return tones[row]["id"] if 0 <= row < len(tones) else None

    def can_step(self, place: QPoint) -> bool:
        """画面上の位置が一覧の上にあり、選択を移せる音色があるかを返す。"""
        return self._table.rowCount() > 1 and _covers(self._table, place)

    def step(self, direction: int) -> None:
        """上下の音色を選ぶ。端の次は、反対の端とする。選んでいなければ、端から始める。"""
        row, count = self._table.currentRow(), self._table.rowCount()
        start = row if row >= 0 else -1 if direction > 0 else 0
        self._table.selectRow((start + direction) % count)

    def _selected(self) -> str | None:
        name = self.current
        if name is None:
            self._state.refused.emit("音色一覧から、音色を選んでください。")
        return name

    def _free_name(self, text: str) -> str:
        base = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:28]
        if not base or not base[0].isalpha():
            base = f"tone_{base}".rstrip("_")
        tones = self._state.song["tones"]
        if find(tones, base) is None:
            return base
        return next(f"{base}_{n}" for n in range(2, 1000) if find(tones, f"{base}_{n}") is None)

    def _fill(self) -> None:
        content, table = self._state.content, self._table
        entries = content.song["tones"]
        table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            name = entry["id"]
            tone, problem = content.tones.get(name), content.problems.get(name)
            used = sum(
                name == track.get("tone")
                or any(key["tone"] == name for key in track.get("keys", ()))
                for track in content.song["tracks"]
            )
            source = tone.document["tone"]["source"] if tone else ""
            label = _SOURCES.get(source, source) if tone else "使えません"
            shown = self._state.tone_names[name]
            values = (shown if tone else f"⚠ {shown}", "", str(used), label)
            detail = f"音源: {label}" if tone else str(problem and problem.message)
            memo = tone.document.get("memo") if tone else ""
            tip = "\n".join(part for part in (shown, memo, f"音色 ID: {name}", detail) if part)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(tip)
                table.setItem(row, column, item)
            button = _button("♪")
            button.setEnabled(tone is not None)
            button.pressed.connect(lambda name=name: self.pressed.emit(name))
            button.released.connect(self.released)
            table.setCellWidget(row, 1, button)
        _fit(table)
        for button in self._buttons[1:]:
            button.setEnabled(bool(entries))
        describe(self, TONES)


def _covers(widget: QWidget, place: QPoint) -> bool:
    return widget.isVisible() and widget.rect().contains(widget.mapFromGlobal(place))


def _table(columns: tuple[str, ...]) -> QTableWidget:
    table = QTableWidget()
    _prepare(table, columns)
    return table


def _prepare(table: QTableWidget, columns: tuple[str, ...]) -> None:
    table.setColumnCount(len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(28)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    # Space や矢印を、画面全体のキー操作に使えるようにする
    table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    table.setShowGrid(False)
    table.setIconSize(QSize(_ICON, _ICON))
    # 選択した行を、ひと続きの色で示す
    table.setStyleSheet(
        "QTableWidget::item:selected { background: palette(highlight);"
        " color: palette(highlighted-text); }"
    )
    header = table.horizontalHeader()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    header.setMinimumSectionSize(30)
    header.setHighlightSections(False)


def _fit(table: QTableWidget) -> None:
    """名前以外の列を、文字が欠けない幅にする。"""
    for column in range(1, table.columnCount()):
        table.resizeColumnToContents(column)
        table.setColumnWidth(column, min(table.columnWidth(column) + 8, 130))


def _stack(
    panel: QWidget, title: str, table: QTableWidget, buttons: tuple[QWidget, ...]
) -> None:
    label = QLabel(title)
    font = label.font()
    font.setBold(True)
    label.setFont(font)
    line = QHBoxLayout()
    line.setSpacing(2)
    line.addWidget(label)
    line.addStretch(1)
    for button in buttons:
        line.addWidget(button)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    layout.addLayout(line)
    layout.addWidget(table, 1)


def _button(text: str, handler: Callable[[], object] | None = None) -> QToolButton:
    button = QToolButton()
    button.setText(text)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if handler:
        button.clicked.connect(lambda: handler())
    return button


def _pan(value: float) -> str:
    if value == 0:
        return "中央"
    return f"{'左' if value < 0 else '右'} {abs(value):g}"


def _track_icon(color: QColor, checked: bool) -> QIcon:
    """トラックの色の四角を返す。選んだトラックには、黒い縁の赤いチェックマークを重ねる。"""
    # 表示倍率を上げても、線がぼやけないようにする
    scale = 4
    pixmap = QPixmap(_ICON * scale, _ICON * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    # 選択した行の色と近い場合も見分けられるよう、縁を付ける
    painter.fillRect(2, 2, 13, 13, QColor("white"))
    painter.fillRect(3, 3, 11, 11, color)
    if checked:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        mark = [QPointF(3.9, 8.8), QPointF(7.3, 12.4), QPointF(13.1, 4.6)]
        for line, width in (("black", 4.5), ("#ff2a2a", 2.3)):
            pen = QPen(QColor(line), width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPolyline(mark)
    painter.end()
    icon = QIcon(pixmap)
    # 選択した行でも、色を変えずに示す
    icon.addPixmap(pixmap, QIcon.Mode.Selected)
    return icon
