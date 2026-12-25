"""MIDI、WAV、Ogg の書き出し画面。"""

import threading
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from retro_music_master.gui.dialogs import file_filter
from retro_music_master.gui.disk import Content
from retro_music_master.gui.qt_dialogs import FileDialog
from retro_music_master.gui.settings import Settings
from retro_music_master.gui.tips import (
    BROWSE,
    EXPORT,
    EXPORT_START,
    EXPORT_STOP,
    RUNNING,
    describe,
)
from retro_music_master.issues import ContentError, IssueError
from retro_music_master.output.audio import (
    MAXIMUM_FADE,
    MAXIMUM_LOOPS,
    SAMPLE_RATES,
    Preview,
    Recording,
    missing_tones,
    save_ogg,
    save_wav,
)
from retro_music_master.output.midi import create_midi, save_midi
from retro_music_master.output.ogg import MAXIMUM_QUALITY
from retro_music_master.output.ogg_library import find_problem
from retro_music_master.synthesis.mixer import decibels

FORMATS = {"wav": "WAV", "ogg": "Ogg Vorbis", "mid": "MIDI"}


class _Canceled(Exception):
    """利用者が中止した。"""


@dataclass(frozen=True)
class Job:
    """1回の書き出しの内容。"""

    path: Path
    kind: str
    tracks: tuple[str, ...]
    rate: int
    quality: int
    preview: Preview | None


class Exporter:
    """別のスレッドで書き出す。画面は、状態を定期的に読み取る。"""

    def __init__(self, content: Content, job: Job) -> None:
        self._content, self._job = content, job
        self.progress = 0.0
        self.finished = False
        self.canceled = False
        self.error: str | None = None
        self.messages: list[str] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run)
        self._thread.start()

    def cancel(self) -> None:
        self._stop.set()

    def wait(self) -> None:
        self._thread.join()

    def _run(self) -> None:
        try:
            self._export()
        except _Canceled:
            self.canceled = True
        except IssueError as error:
            self.error = "\n".join(issue.message for issue in error.issues[:5])
        except Exception as error:
            # 予期しない失敗でも、画面を止めずに理由を示す
            self.error = f"{type(error).__name__}: {error}"
        self.finished = True

    def _export(self) -> None:
        job, song, tones = self._job, self._content.song, self._content.tones
        warnings = list(self._content.problems.values())
        if job.kind == "mid":
            midi = create_midi(song, tones, job.tracks)
            save_midi(job.path, song, midi, True)
            self.messages = [issue.message for issue in midi.warnings]
            return
        errors = missing_tones(song, warnings, job.tracks)
        if errors:
            raise ContentError(errors)
        recording = Recording(song, tones, job.rate, job.preview, job.tracks)
        recording.progress = self._advance
        if job.kind == "ogg":
            save_ogg(job.path, recording, job.quality, True, False)
        else:
            save_wav(job.path, recording, True)
        level = decibels(recording.final_peak)
        peak = "無音" if level is None else f"{level:.1f} dB"
        self.messages = [f"長さ {recording.duration:.1f} 秒、最大振幅 {peak}"]
        self.messages += [issue.message for issue in recording.warnings()]

    def _advance(self, progress: float) -> None:
        self.progress = progress
        if self._stop.is_set():
            raise _Canceled


class ExportDialog(QDialog):
    """形式と保存先を選んで書き出す。今の画面の内容を使い、消音と単独再生は反映しない。"""

    def __init__(self, parent: QWidget, content: Content, song: Path, settings: Settings) -> None:
        super().__init__(parent)
        self.setWindowTitle("書き出し")
        self.setMinimumWidth(560)
        self._content, self._song, self._settings = content, song, settings
        self.exporter: Exporter | None = None
        has_loop = content.song["loop_start"] is not None

        self.kind = QComboBox()
        for name, label in FORMATS.items():
            self.kind.addItem(label, name)
        self.purpose = QComboBox()
        self.purpose.addItem("ゲーム用（ループの位置を記録）" if has_loop else "1回の演奏", False)
        if has_loop:
            self.purpose.addItem("鑑賞用（指定した回数を演奏してフェード）", True)
        self.loops = QSpinBox(minimum=1, maximum=MAXIMUM_LOOPS, value=settings.export_loops)
        self.fade = QDoubleSpinBox(minimum=0, maximum=MAXIMUM_FADE, decimals=1)
        self.fade.setValue(settings.export_fade)
        self.rate = QComboBox()
        for rate in SAMPLE_RATES:
            self.rate.addItem(f"{rate:,} Hz", rate)
        self.quality = QSpinBox(minimum=0, maximum=MAXIMUM_QUALITY, value=settings.export_quality)
        self.tracks = QListWidget()
        self.tracks.setMaximumHeight(150)
        for track in content.song["tracks"]:
            item = QListWidgetItem(track["name"])
            item.setData(Qt.ItemDataRole.UserRole, track["id"])
            item.setCheckState(Qt.CheckState.Checked)
            self.tracks.addItem(item)
        self.path = QLineEdit()
        self._browse = QPushButton("参照…")
        self._browse.clicked.connect(self._choose)
        line = QHBoxLayout()
        line.addWidget(self.path, 1)
        line.addWidget(self._browse)

        self._form = QFormLayout()
        self._form.addRow("形式", self.kind)
        self._form.addRow("用途", self.purpose)
        self._form.addRow("ループの回数", self.loops)
        self._form.addRow("フェードの長さ（秒）", self.fade)
        self._form.addRow("サンプルレート", self.rate)
        self._form.addRow("音質（0～10）", self.quality)
        self._form.addRow("トラック", self.tracks)
        self._form.addRow("保存先", line)
        self._bar = QProgressBar(maximum=1000)
        self._message = QLabel()
        self._message.setWordWrap(True)
        self._message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.start = QPushButton("書き出す")
        self.start.setDefault(True)
        self.start.clicked.connect(self.run)
        self.stop = QPushButton("閉じる")
        self.stop.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.start)
        buttons.addWidget(self.stop)
        layout = QVBoxLayout(self)
        layout.addLayout(self._form)
        layout.addWidget(self._bar)
        layout.addWidget(self._message)
        layout.addLayout(buttons)
        self._bar.hide()
        self._timer = QTimer(self, interval=50)
        self._timer.timeout.connect(self._refresh)

        self.kind.setCurrentIndex(max(0, self.kind.findData(settings.export_kind)))
        self.rate.setCurrentIndex(max(0, self.rate.findData(settings.export_rate)))
        if has_loop and settings.export_preview:
            self.purpose.setCurrentIndex(1)
        folder = Path(settings.export_folder) if settings.export_folder else song.parent.parent
        name = song.name.partition(".")[0]
        self.path.setText(str(folder / f"{name}.{self.kind.currentData()}"))
        self.kind.currentIndexChanged.connect(self._change_kind)
        self.purpose.currentIndexChanged.connect(self._show_fields)
        self._change_kind()
        fields = {**EXPORT, "_browse": BROWSE}
        special = [(getattr(self, name), (text, RUNNING)) for name, text in fields.items()]
        describe(self, special=(*special, (self.start, EXPORT_START), (self.stop, EXPORT_STOP)))

    def run(self) -> None:
        """入力を確かめて、書き出しを始める。"""
        tracks = tuple(
            item.data(Qt.ItemDataRole.UserRole)
            for item in (self.tracks.item(row) for row in range(self.tracks.count()))
            if item.checkState() is Qt.CheckState.Checked
        )
        kind = self.kind.currentData()
        path = Path(self.path.text().strip())
        if path.suffix.lower() != f".{kind}":
            path = path.with_name(f"{path.name}.{kind}")
            self.path.setText(str(path))
        if not tracks:
            self._message.setText("書き出すトラックを選んでください。")
            return
        if path.exists() and not self._confirm(path):
            return
        preview = None
        if self.purpose.currentData() and kind != "mid":
            preview = Preview(self.loops.value(), self.fade.value())
        rate = self.rate.currentData()
        job = Job(path, kind, tracks, rate, self.quality.value(), preview)
        self._remember(path)
        self.exporter = Exporter(self._content, job)
        self._message.setText("書き出しています…")
        self._bar.setValue(0)
        self._bar.setVisible(kind != "mid")
        self._set_running(True)
        self._timer.start()

    def _refresh(self) -> None:
        exporter = self.exporter
        assert exporter
        self._bar.setValue(round(exporter.progress * 1000))
        if not exporter.finished:
            if exporter.progress >= 1:
                self._message.setText("確かめて保存しています…")
            return
        self._timer.stop()
        self._set_running(False)
        self._bar.hide()
        if exporter.canceled:
            self._message.setText("中止しました。ファイルは変わっていません。")
        elif exporter.error:
            self._message.setText(f"書き出せませんでした。\n{exporter.error}")
        else:
            self._message.setText("\n".join(["書き出しました。", *exporter.messages]))

    def _set_running(self, running: bool) -> None:
        self.start.setEnabled(not running)
        self.stop.setText("中止" if running else "閉じる")
        for row in range(self._form.rowCount()):
            field = self._form.itemAt(row, QFormLayout.ItemRole.FieldRole)
            if field.widget():
                field.widget().setEnabled(not running)
        self.path.setEnabled(not running)
        self._browse.setEnabled(not running)

    @property
    def exporting(self) -> bool:
        return self.exporter is not None and not self.exporter.finished

    def reject(self) -> None:
        """書き出している間は、閉じる代わりに中止する。

        窓の閉じるボタンと close() からも、Qt がここを呼ぶ。中で close() を呼ぶと閉じなくなる。
        """
        if self.exporter and self.exporting:
            self.exporter.cancel()
            self._message.setText("中止しています…")
            return
        super().reject()

    def _confirm(self, path: Path) -> bool:
        answer = QMessageBox.question(self, "上書きの確認", f"すでにあります。上書きしますか？\n{path}")
        return answer is QMessageBox.StandardButton.Yes

    def _choose(self) -> None:
        kind = self.kind.currentData()
        options = FileDialog.Option.DontConfirmOverwrite
        name, _ = FileDialog.getSaveFileName(
            self, "保存先", self.path.text(), file_filter(FORMATS[kind], f".{kind}"), options=options
        )
        if name:
            self.path.setText(name)

    def _change_kind(self) -> None:
        kind = self.kind.currentData()
        path = Path(self.path.text())
        if path.suffix.lower().lstrip(".") in FORMATS:
            self.path.setText(str(path.with_suffix(f".{kind}")))
        problem = find_problem() if kind == "ogg" else None
        self._message.setText(str(problem) if problem else "")
        self.start.setEnabled(problem is None)
        self._show_fields()

    def _show_fields(self) -> None:
        """選んだ形式に関係のある項目だけを示す。"""
        audio = self.kind.currentData() != "mid"
        preview = audio and bool(self.purpose.currentData())
        for field, visible in (
            (self.purpose, audio),
            (self.loops, preview),
            (self.fade, preview),
            (self.rate, audio),
            (self.quality, self.kind.currentData() == "ogg"),
        ):
            self._form.setRowVisible(field, visible)

    def _remember(self, path: Path) -> None:
        settings = self._settings
        settings.export_kind = self.kind.currentData()
        settings.export_preview = bool(self.purpose.currentData())
        settings.export_loops = self.loops.value()
        settings.export_fade = self.fade.value()
        settings.export_rate = self.rate.currentData()
        settings.export_quality = self.quality.value()
        settings.export_folder = str(path.parent)
