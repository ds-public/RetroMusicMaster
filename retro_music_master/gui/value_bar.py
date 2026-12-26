"""選択した音符や、変化曲線の点を、数値で変える欄。"""

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QStackedWidget,
    QWidget,
)

from retro_music_master.gui.change_view import JOIN_LABELS, ChangeView
from retro_music_master.gui.lanes import LANES
from retro_music_master.gui.note_actions import NoteActions
from retro_music_master.gui.state import State
from retro_music_master.gui.tips import GLIDE, GLIDE_FROM, LEGATO, VALUES, describe, named
from retro_music_master.song.document import Note
from retro_music_master.song.fields import MAXIMUM_TICK
from retro_music_master.song.pitch import note_name


_PREVIOUS = "前の音"
_VARIOUS = "さまざま"


class PhraseFields(QWidget):
    """選択した音符の、滑りの時間、滑り始める高さ、レガート。複数の音符にもまとめて使う。"""

    def __init__(self, state: State, edit: Callable[[str, int | str | bool | None], None]) -> None:
        super().__init__()
        self._state, self._edit = state, edit
        # 値が揃っていないときは -1 とし、「さまざま」と示す
        self.glide = QSpinBox(minimum=0, maximum=MAXIMUM_TICK, singleStep=30)
        self.glide.setKeyboardTracking(False)
        self.source = QLineEdit()
        self.legato = QCheckBox("レガート")
        self.problem = QLabel()
        self.problem.setStyleSheet("color: #e5484d;")
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        for label, field, width in (("滑り", self.glide, 80), ("滑り始め", self.source, 60)):
            line.addWidget(QLabel(label))
            field.setFixedWidth(width)
            line.addWidget(field)
            line.addSpacing(8)
        line.addWidget(self.legato)
        line.addWidget(self.problem)
        self.glide.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.glide.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        for field in (self.glide, self.source, self.legato):
            keep_keys(field)
        special = ((self.glide, GLIDE), (self.source, GLIDE_FROM), (self.legato, LEGATO))
        describe(self, special=special)
        self._showing = False
        self.glide.valueChanged.connect(self._set_glide)
        self.source.editingFinished.connect(self._set_source)
        self.legato.clicked.connect(lambda on: self._edit("legato", on))

    def show_notes(self, notes: list[Note]) -> None:
        self._showing = True
        track = self._state.track
        self.setVisible(track is not None and track["type"] != "drum")
        lengths, sources, joined = (
            {note.get(name, default) for note in notes}
            for name, default in (("glide", 0), ("glide_from", None), ("legato", False))
        )
        mixed = len(lengths) > 1
        self.glide.setMinimum(-1 if mixed else 0)
        self.glide.setSpecialValueText(_VARIOUS if mixed else "なし")
        self.glide.setValue(-1 if mixed else next(iter(lengths)))
        same = next(iter(sources)) if len(sources) == 1 else None
        self.source.setText("" if same is None else note_name(same))
        self.source.setPlaceholderText(_VARIOUS if len(sources) > 1 else _PREVIOUS)
        self.legato.setTristate(len(joined) > 1)
        self.legato.setCheckState(
            Qt.CheckState.PartiallyChecked if len(joined) > 1
            else Qt.CheckState.Checked if True in joined else Qt.CheckState.Unchecked
        )  # fmt: skip
        self._show_problem(notes)
        self._showing = False

    def _show_problem(self, notes: list[Note]) -> None:
        """反映されない指定の理由を、1つ示す。"""
        marks = self._state.marks
        found = [
            problem
            for note in notes
            if note["id"] in marks
            for problem in (marks[note["id"]].glide_problem, marks[note["id"]].legato_problem)
            if problem
        ]
        self.problem.setText(f"⚠ {found[0]}" if found else "")
        self.problem.setToolTip("\n".join(dict.fromkeys(found)))

    def _set_glide(self, value: int) -> None:
        if not self._showing and value >= 0:
            self._edit("glide", value)

    def _set_source(self) -> None:
        if self._showing or not self.source.isModified():
            return
        self.source.setModified(False)
        text = self.source.text().strip()
        self._edit("glide_from", (int(text) if text.isdigit() else text) if text else None)


class _KeyKeeper(QObject):
    """入力欄の中で使うキーを、画面全体の操作に渡さない。"""

    _KEYS = frozenset(
        {
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
            Qt.Key.Key_Home,
            Qt.Key.Key_End,
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Delete,
            Qt.Key.Key_Space,
        }
    )

    def eventFilter(self, _target: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ShortcutOverride:
            assert isinstance(event, QKeyEvent)
            if event.key() in self._KEYS:
                event.accept()
                return True
        return False


def keep_keys(field: QWidget) -> None:
    """矢印などを、音符の移動ではなく欄の操作に使う。"""
    field.installEventFilter(_KeyKeeper(field))


class ValueBar(QStackedWidget):
    """選んだものに合わせて、1つの音符、複数の音符、曲線の点の欄を切り替える。"""

    def __init__(self, state: State, actions: NoteActions, changes: ChangeView) -> None:
        super().__init__()
        self._state, self._actions, self._changes = state, actions, changes
        # 値を表示している間は、編集として扱わない
        self._showing = False
        self._hint = QLabel(
            "音符: 空いた場所のドラッグで追加、音符のドラッグで移動、右端で長さ、"
            "Ctrl＋ドラッグで複製、Ctrl＋クリックか右ドラッグで選択、右クリックでメニュー"
        )
        self._hint.setEnabled(False)
        self.addWidget(self._hint)

        self.start, self.pitch = QLineEdit(), QLineEdit()
        self.length = QSpinBox(minimum=1, maximum=MAXIMUM_TICK, singleStep=60)
        self.velocity = QSpinBox(minimum=1, maximum=127)
        self.phrase, self.phrases = (PhraseFields(state, self._set_phrase) for _ in range(2))
        self._note_page = self._page(
            ("開始", self.start, 90), ("長さ", self.length, 80),
            ("音高", self.pitch, 60), ("強さ", self.velocity, 80),
            ("", self.phrase, 0),
        )  # fmt: skip
        self.start.editingFinished.connect(lambda: self._set_note("start", self.start))
        self.pitch.editingFinished.connect(lambda: self._set_note("pitch", self.pitch))
        self.length.valueChanged.connect(lambda: self._set_note("length", self.length))
        self.velocity.valueChanged.connect(lambda: self._set_note("velocity", self.velocity))

        self._count = QLabel()
        self.ticks = QSpinBox(minimum=-MAXIMUM_TICK, maximum=MAXIMUM_TICK, singleStep=120)
        self.semitones = QSpinBox(minimum=-95, maximum=95)
        self.change = QSpinBox(minimum=-126, maximum=126)
        self._notes_page = self._page(
            ("", self._count, 0), ("位置の増減", self.ticks, 80),
            ("音高の増減", self.semitones, 80), ("強さの増減", self.change, 80),
            ("", self.phrases, 0),
        )  # fmt: skip
        self.ticks.editingFinished.connect(self._change_notes)
        self.semitones.editingFinished.connect(self._change_notes)
        self.change.editingFinished.connect(self._change_notes)

        self.place = QLineEdit()
        self.value = QDoubleSpinBox(decimals=3, singleStep=0.05)
        self.join = QComboBox()
        for name, label in JOIN_LABELS.items():
            self.join.addItem(label, name)
        self._point_page = self._page(
            ("点の位置", self.place, 90), ("値", self.value, 110),
            ("次の点までのつなぎ方", self.join, 70),
        )  # fmt: skip
        self.place.editingFinished.connect(self._set_place)
        self.value.valueChanged.connect(lambda: self._set_point(value=self.value.value()))
        self.join.currentIndexChanged.connect(lambda: self._set_point(join=self.join.currentData()))

        for box in (self.length, self.velocity, self.value):
            # 入力の途中の値では変えない
            box.setKeyboardTracking(False)
        for signal in (state.song_changed, state.track_changed, state.note_changed):
            signal.connect(self.show_values)
        describe(self, special=named(self, VALUES))
        self.show_values()

    def _page(self, *fields: tuple[str, QWidget, int]) -> QWidget:
        page = QWidget()
        line = QHBoxLayout(page)
        line.setContentsMargins(0, 0, 0, 0)
        for label, field, width in fields:
            if label:
                line.addWidget(QLabel(label))
            keep_keys(field)
            if width:
                field.setFixedWidth(width)
            editor = field
            if isinstance(field, QAbstractSpinBox):
                field.setAlignment(Qt.AlignmentFlag.AlignRight)
                field.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                editor = field.lineEdit()
            if isinstance(editor, QLineEdit):
                # 確定した後は、Space などを画面全体の操作に使えるようにする
                editor.returnPressed.connect(self._changes.setFocus)
            line.addWidget(field)
            line.addSpacing(8)
        line.addStretch(1)
        self.addWidget(page)
        return page

    def show_values(self) -> None:
        self._showing = True
        state, note = self._state, self._state.note
        points, index = self._changes.points, state.point
        if index is not None and index < len(points):
            tick, value, join = points[index]
            self.place.setText(state.meters.text(tick))
            lane = LANES[self._changes.kind]
            self.value.setRange(lane.low, lane.high)
            self.value.setSingleStep(lane.step)
            self.value.setSuffix(lane.unit)
            self.value.setValue(value)
            self.join.setCurrentIndex(self.join.findData(join))
            self.setCurrentWidget(self._point_page)
        elif note:
            self.start.setText(state.meters.text(note["start"]))
            self.length.setValue(note["length"])
            self.pitch.setText(note_name(note["pitch"]))
            self.pitch.setToolTip(f"{VALUES['pitch']}\n今のノート番号: {note['pitch']}")
            self.velocity.setValue(note["velocity"])
            self.phrase.show_notes([note])
            self.setCurrentWidget(self._note_page)
        elif state.selected:
            self._count.setText(f"{len(state.selected)} 個の音符")
            for box in (self.ticks, self.semitones, self.change):
                box.setValue(0)
            self.phrases.show_notes(state.selected_notes())
            self.setCurrentWidget(self._notes_page)
        else:
            self.setCurrentWidget(self._hint)
        self._showing = False

    def _set_note(self, name: str, field: QLineEdit | QSpinBox) -> None:
        note = self._state.note
        if self._showing or note is None:
            return
        if isinstance(field, QSpinBox):
            value: int | str = field.value()
        else:
            text = field.text().strip()
            # ノート番号でも入力できるようにする
            value = int(text) if text.isdigit() else text
            shown = {
                "start": self._state.meters.text(note["start"]),
                "pitch": note_name(note["pitch"]),
            }
            if text == shown[name]:
                return
        if value != note[name]:
            self._edit(lambda: self._actions.update([{"id": note["id"], name: value}]))

    def _set_phrase(self, name: str, value: int | str | bool | None) -> None:
        """選択中のすべての音符の、滑りかレガートの項目を変える。"""
        notes = self._state.selected_notes()
        if notes:
            values = [{"id": note["id"], name: value} for note in notes]
            self._edit(lambda: self._actions.update(values))

    def _change_notes(self) -> None:
        if self._showing:
            return
        ticks, semitones, change = (
            box.value() for box in (self.ticks, self.semitones, self.change)
        )
        if ticks or semitones:
            self._edit(lambda: self._actions.move(ticks, semitones))
        elif change:
            identifiers = list(self._state.selected)
            self._edit(lambda: self._actions.change_velocity(identifiers, change))

    def _set_place(self) -> None:
        index, points = self._state.point, self._changes.points
        if self._showing or index is None or index >= len(points):
            return
        text = self.place.text().strip()
        if text != self._state.meters.text(points[index][0]):
            try:
                tick = self._state.meters.parse(text)
            except ValueError:
                # 読めない入力は、元の値に戻す
                self.show_values()
                return
            self._edit(lambda: self._changes.change_point(tick=tick))

    def _set_point(self, value: float | None = None, join: str | None = None) -> None:
        if not self._showing and self._state.point is not None:
            self._edit(lambda: self._changes.change_point(value=value, join=join))

    def _edit(self, action: Callable[[], bool]) -> None:
        """編集し、断られた場合は欄を今の値に戻す。"""
        action()
        self.show_values()
