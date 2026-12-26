"""定番パターンを選んで、曲に加える画面。"""

from dataclasses import dataclass
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QWidget,
)

from retro_music_master.gui.dialogs import LiveDialog
from retro_music_master.gui.editor import first_message
from retro_music_master.gui.state import State
from retro_music_master.gui.tips import PATTERN, PLAY, describe, named
from retro_music_master.issues import IssueError
from retro_music_master.song.patterns import (
    MAXIMUM_BARS,
    SOURCES,
    Pattern,
    Placed,
    load_patterns,
    place_pattern,
)


@dataclass(frozen=True)
class PatternChoice:
    """前回の選択。次に開いたときの初期値にする。"""

    source: str = "PSG"
    pattern: str = ""
    bars: int = 4
    alone: bool = False


class PatternDialog(LiveDialog):
    def __init__(self, parent: QWidget, state: State, choice: PatternChoice) -> None:
        super().__init__(parent, state, "定番パターンを追加")
        self._patterns: list[Pattern] = []
        self._placed: Placed | None = None
        self._started = False
        self.source, self.genre, self.pattern = QComboBox(), QComboBox(), QComboBox()
        for name, source in SOURCES.items():
            self.source.addItem(source.label, name)
        self._source_note, self._note = QLabel(), QLabel()
        self._note.setWordWrap(True)
        # 型を替えても、画面の大きさが変わらないようにする
        self._note.setMinimumSize(420, self._note.fontMetrics().lineSpacing() * 2)
        self._broken = QLabel(wordWrap=True)
        self.bar = QSpinBox(minimum=1, maximum=MAXIMUM_BARS)
        self.bar.setValue(state.meters.locate(round(state.tick))[0])
        self.bars = QSpinBox(minimum=1, maximum=MAXIMUM_BARS, value=choice.bars, suffix=" 小節")
        self.track = QComboBox()
        self.track.addItem("新しいトラック", None)
        for track in state.song["tracks"]:
            if track["type"] == "drum":
                self.track.addItem(track["name"], track["id"])
        self.replace = QCheckBox("範囲にある音符を、先に消す")
        self.alone = QCheckBox("ほかのトラックを鳴らさずに試聴する")
        self.alone.setChecked(choice.alone)

        form = QFormLayout(self)
        form.addRow("音源", self.source)
        form.addRow("", self._source_note)
        form.addRow("ジャンル", self.genre)
        form.addRow("型", self.pattern)
        form.addRow("", self._note)
        form.addRow("開始の小節", self.bar)
        form.addRow("小節数", self.bars)
        form.addRow("追加先", self.track)
        form.addRow("", self.replace)
        form.addRow(self._broken)
        form.addRow(self._play, self.alone)
        form.addRow(self._problem)
        kinds = QDialogButtonBox.StandardButton
        self._buttons = QDialogButtonBox(kinds.Ok | kinds.Cancel)
        self._ok = self._buttons.button(kinds.Ok)
        self._ok.setText("追加")
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        form.addRow(self._buttons)

        self.source.setCurrentIndex(max(0, self.source.findData(choice.source)))
        self._fill_source(choice.pattern)
        self.source.currentIndexChanged.connect(lambda: self._fill_source(self.pattern.currentData()))
        self.genre.currentIndexChanged.connect(lambda: self._fill_genre())
        self.pattern.currentIndexChanged.connect(lambda: self._update())
        self.track.currentIndexChanged.connect(lambda: self._update())
        self.replace.toggled.connect(lambda: self._update())
        self.alone.toggled.connect(lambda: self._update())
        for box in (self.bar, self.bars):
            box.valueChanged.connect(lambda: self._update())
        describe(self, special=(*named(self, PATTERN), (self._play, PLAY)))

    def choice(self) -> PatternChoice:
        return PatternChoice(
            self.source.currentData(),
            self.pattern.currentData() or "",
            self.bars.value(),
            self.alone.isChecked(),
        )

    def place(self) -> Placed | None:
        """今の選択で加える内容を返す。加えられない場合は None とする。"""
        return self._placed

    def operations(self) -> list[dict[str, Any]]:
        return self._placed.operations if self._placed else []

    def done(self, result: int) -> None:
        # この画面で始めた試聴は、範囲の外へ続けない
        if self._started and self._playing:
            self._toggle_play()
        super().done(result)

    # ---- 一覧 ----

    def _fill_source(self, name: str | None) -> None:
        """音源の型を読み直す。同じ型があれば、音源を替えても選んだままにする。"""
        source = self.source.currentData()
        self._patterns, issues = load_patterns(source)
        self._source_note.setText(SOURCES[source].description)
        self._broken.setText("\n".join(issue.message for issue in issues))
        self._broken.setVisible(bool(issues))
        selected = next((item for item in self._patterns if item.id == name), None)
        genres = list(dict.fromkeys(item.genre for item in self._patterns))
        self.genre.blockSignals(True)
        self.genre.clear()
        self.genre.addItems(genres)
        if selected:
            self.genre.setCurrentText(selected.genre)
        self.genre.blockSignals(False)
        self._fill_genre(name)

    def _fill_genre(self, name: str | None = None) -> None:
        self.pattern.blockSignals(True)
        self.pattern.clear()
        for item in self._patterns:
            if item.genre == self.genre.currentText():
                self.pattern.addItem(item.label, item.id)
        self.pattern.setCurrentIndex(max(0, self.pattern.findData(name)) if self.pattern.count() else -1)
        self.pattern.blockSignals(False)
        self._update()

    # ---- 反映 ----

    def _update(self) -> None:
        """選択から加える内容を作り、試聴に反映する。"""
        self.replace.setEnabled(self.track.currentData() is not None)
        name = self.pattern.currentData()
        pattern = next((item for item in self._patterns if item.id == name), None)
        self._placed, problem = None, ""
        if pattern is None:
            self._note.setText("")
            problem = "使えるパターンがありません。"
        else:
            beats, unit = pattern.meter
            slowest, fastest = pattern.tempo
            self._note.setText(
                f"{pattern.description}\n{beats}/{unit} 拍子、テンポの目安 {slowest}～{fastest}"
            )
            state, track = self._state, self.track.currentData()
            try:
                # 曲末を超える場合は、断らずに曲末を延ばす
                song = {**state.song, "length": None}
                self._placed = place_pattern(
                    song, state.content.tones, pattern, self.bar.value(), self.bars.value(),
                    track, track is not None and self.replace.isChecked(),
                )  # fmt: skip
                self._placed.operations.extend(state.lengthen(self._placed.end))
            except IssueError as error:
                problem = first_message(error)
        self._problem.setText(problem)
        self._ok.setEnabled(self._placed is not None)
        self._timer.start()

    def _preview(self) -> None:
        placed = self._placed
        if placed is None:
            return
        solo = placed.track if self.alone.isChecked() else None
        problem = self._state.preview(
            placed.operations, placed.tones, (placed.start, placed.end), solo
        )
        if problem:
            self._problem.setText(problem)
            self._ok.setEnabled(False)

    def _toggle_play(self) -> None:
        # 値を変えた直後でも、今の選択を鳴らす
        if self._timer.isActive():
            self._timer.stop()
            self._preview()
        super()._toggle_play()
        self._started = self._playing
