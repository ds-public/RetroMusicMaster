"""画面全体。部品とメニューをつなぎ、編集と試聴を管理する。"""

from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QKeyEvent,
    QKeySequence,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from retro_music_master import work
from retro_music_master.gui.bar_actions import BarActions
from retro_music_master.gui.device import Device, PlaybackError
from retro_music_master.gui.dialogs import SongDialog, file_filter
from retro_music_master.gui.editor import first_message, same_song
from retro_music_master.gui.engine import Engine
from retro_music_master.gui.export import ExportDialog
from retro_music_master.gui.help import AboutDialog, open_folder, open_page
from retro_music_master.gui.note_actions import NoteActions
from retro_music_master.gui.panels import TonePanel, TrackPanel
from retro_music_master.gui.qt_dialogs import FileDialog
from retro_music_master.gui.roll import RollPanel
from retro_music_master.gui.session import TITLE, Session, Update
from retro_music_master.gui.settings import load_settings, save_settings
from retro_music_master.gui.song_tabs import SongTabs
from retro_music_master.gui.state import Difference, State, compare
from retro_music_master.gui.theme import (
    apply_theme,
    is_dark,
    keep_accent,
    notice_style,
    unsaved_style,
)
from retro_music_master.gui.tips import (
    ACTIONS,
    SNAP,
    SONG_BUTTON,
    SWITCH,
    VOLUME,
    Tips,
    describe,
    describe_menus,
)
from retro_music_master.gui.value_bar import ValueBar, keep_keys
from retro_music_master.gui.work_lock import WorkLock
from retro_music_master.gui.work_request import StartRequest
from retro_music_master.issues import ContentError, IssueError
from retro_music_master.output.audio import DEFAULT_RATE, SAMPLE_RATES
from retro_music_master.software import Software, load_software
from retro_music_master.song.folder import SONG_EXTENSION, Tone, with_tone
from retro_music_master.song.operations import Edited, apply_operations
from retro_music_master.song.pitch import note_name
from retro_music_master.synthesis.mixer import decibels, safe_volume

# 再生位置の表示と、外部の更新を調べる間隔（ミリ秒）
_PLAY_INTERVAL = 25
_IDLE_INTERVAL = 100
_DISK_INTERVAL = 500
_WORK_INTERVAL = 500
_NOTICE_TIME = 8000
# 窓の枠とタイトルバーの、おおよその大きさ
_FRAME = 8
_TITLE_BAR = 32
# 操作バーに示す曲名の幅の上限（ピクセル）。長い名前は途中を省く
_NAME_WIDTH = 320
# 編集した音符を鳴らす長さ（ミリ秒）
_SOUND_TIME = 250
_SNAPS = (
    ("1/4", 480), ("1/4 三連", 320), ("1/8", 240), ("1/8 三連", 160),
    ("1/16", 120), ("1/16 三連", 80), ("1/32", 60), ("1/32 三連", 40), ("なし", 0),
)  # fmt: skip


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self._lock = WorkLock(self, self._release_lock)
        self._settings, problem = load_settings()
        apply_theme(self._settings.theme)
        self._state = State()
        self._tabs = SongTabs(self)
        self._state.apply = self.edit
        self._state.preview = self.preview
        self._state.toggle_play = self.toggle_play
        self._state.is_playing = lambda: self._engine.status().playing
        self._failure: str | None = None
        self._shown = False
        self._following = False
        self._comparing = False
        # 確定していない設定を試聴しているか
        self._previewing = False
        # 確定していない設定を試聴する間だけ、繰り返す範囲
        self._preview_span: tuple[int, int] | None = None
        rate = self._settings.export_rate
        self._engine = Engine(rate if rate in SAMPLE_RATES else DEFAULT_RATE)
        self._device = Device(self._engine)

        self._roll = RollPanel(self._state)
        self._actions = self._roll.actions
        self._tracks = TrackPanel(self._state)
        self._tones = TonePanel(self._state)
        self._tracks.chosen_tone = lambda: self._tones.current
        self._values = ValueBar(self._state, self._actions, self._roll.changes)
        self._left = QSplitter(Qt.Orientation.Vertical)
        self._left.addWidget(self._tracks)
        self._left.addWidget(self._tones)
        self._left.setSizes([420, 260])
        self._columns = QSplitter(Qt.Orientation.Horizontal)
        self._columns.addWidget(self._left)
        self._columns.addWidget(self._roll)
        self._columns.setStretchFactor(1, 1)
        self._columns.setCollapsible(1, False)
        self._columns.setSizes([500, 900])
        self._notice = QLabel()
        self._notice.setWordWrap(True)
        self._notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._notice.hide()
        self._notice_timer = QTimer(self, singleShot=True, interval=_NOTICE_TIME)
        self._notice_timer.timeout.connect(self._notice.hide)
        center = QWidget()
        layout = QVBoxLayout(center)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.addWidget(self._tabs)
        layout.addWidget(self._notice)
        layout.addWidget(self._columns, 1)
        layout.addWidget(self._values)
        self._values.setFixedHeight(self._values.sizeHint().height())
        self.setCentralWidget(center)
        self.setContentsMargins(6, 0, 6, 0)
        self.setAcceptDrops(True)
        self._create_actions()
        self._create_status_bar()
        self._connect()
        self._restore()

        self._sound_timer = QTimer(self, singleShot=True, interval=_SOUND_TIME)
        self._sound_timer.timeout.connect(self._release)
        self._timer = QTimer(self, interval=_IDLE_INTERVAL)
        self._timer.timeout.connect(self._refresh_playback)
        self._timer.start()
        self._disk_timer = QTimer(self, interval=_DISK_INTERVAL)
        self._disk_timer.timeout.connect(self._check_disk)
        self._disk_timer.start()
        recent = self._settings.recent
        if recent and Path(recent[0]).parent.parent.is_dir():
            self._session.folder = Path(recent[0]).parent.parent
        # 起動した直後から、保存先を決めずに作曲できるようにする
        self._session.start()
        if problem:
            self.notify(problem)
        self._start_request = StartRequest(
            self,
            lambda: bool(self._tabs.unsaved),
            self._unsaved_names,
            self._tabs.save_all,
            self._tabs.discard_all,
            self.notify,
        )
        self._tabs.updated.connect(lambda *_: self._start_request.track())
        self._tabs.closed.connect(self._start_request.track)
        self._tabs.closed.connect(self._show_song)
        self._work_timer = QTimer(self, interval=_WORK_INTERVAL)
        self._work_timer.timeout.connect(self._check_work)
        self._work_timer.start()
        # AI の作業中に開いた場合は、最初から操作を止める
        self._check_work()

    @property
    def _session(self) -> Session:
        """表示中の曲。タブを切り替えると変わるため、覚えておかずに毎回調べる。"""
        return self._tabs.current

    # ---- 組み立て ----

    def _create_actions(self) -> None:
        tabs, actions = self._tabs, self._actions

        def explain(action: QAction, key: str) -> QAction:
            """キーを割り当て、説明とキーをツールチップにする。

            複数のキーは「、」で区切り、メニューには最初のキーを示す。
            """
            entry = ACTIONS[action.text()]
            text, reason = entry if isinstance(entry, tuple) else (entry, "")
            if key:
                action.setShortcuts([QKeySequence(one) for one in key.split("、")])
            for name, arrow in (("Left", "←"), ("Right", "→"), ("Up", "↑"), ("Down", "↓")):
                key = key.replace(name, arrow)
            action.setToolTip(f"{text}（{key}）" if key else text)
            action.setProperty("off_reason", reason)
            return action

        def add(
            menu: QMenu, text: str, handler: Callable[[], object], key: str = ""
        ) -> QAction:
            action = explain(QAction(text, self), key)
            action.triggered.connect(lambda _=False: handler())
            menu.addAction(action)
            return action

        def toggle(menu: QMenu, text: str, handler: Callable[[bool], object], key: str) -> QAction:
            action = explain(QAction(text, self, checkable=True), key)
            action.toggled.connect(handler)
            menu.addAction(action)
            return action

        menus = self.menuBar()
        menu = menus.addMenu("ファイル")
        self.new_action = add(menu, "新規", tabs.create, "Ctrl+N")
        self.open_action = add(menu, "開く…", self.choose_song, "Ctrl+O")
        self._recent = menu.addMenu("最近使った曲")
        self._recent.aboutToShow.connect(self._fill_recent)
        menu.addSeparator()
        self.save_action = add(menu, "保存", lambda: self._session.save(), "Ctrl+S")
        add(menu, "別の曲フォルダに保存…", lambda: self._session.save_as(), "Ctrl+Shift+S")
        self.save_all_action = add(menu, "すべて保存", self.save_all, "Ctrl+Alt+S")
        self.duplicate_action = add(menu, "曲を複製", self.duplicate_song)
        export = add(menu, "書き出し…", self.export, "Ctrl+E")
        menu.addSeparator()
        add(menu, "曲の設定…", self.edit_song)
        menu.addSeparator()
        add(menu, "曲を閉じる", lambda: tabs.close_song(tabs.current), "Ctrl+W")
        add(menu, "終了", self.close)

        menu = menus.addMenu("編集")
        self.undo_action = add(menu, "元に戻す", lambda: self._session.undo(), "Ctrl+Z")
        self.redo_action = add(menu, "やり直し", lambda: self._session.redo(), "Ctrl+Y")
        # 操作バーでは、離れた位置からも見分けられるよう記号を付ける
        self.undo_action.setIconText("↶ 元に戻す")
        self.redo_action.setIconText("↷ やり直し")
        menu.addSeparator()
        add(menu, "切り取り", lambda: self._target.cut(), "Ctrl+X")
        add(menu, "コピー", lambda: self._target.copy(), "Ctrl+C")
        # メニューを押すときはマウスが離れているため、Ctrl+V とは分ける
        add(menu, "再生位置へ貼り付け", self._paste_at_playhead)
        add(menu, "直後へ複製", lambda: self._target.duplicate(), "Ctrl+D")
        add(menu, "削除", self._delete, "Delete")
        add(menu, "すべての音符を選択", self._select_all, "Ctrl+A")
        menu.addSeparator()
        add(menu, "トラックをコピー", self._tracks.copy, "Ctrl+Shift+C")
        add(menu, "トラックを貼り付け", self._tracks.paste, "Ctrl+Shift+V")
        add(menu, "音色をコピー", self._tones.copy)
        add(menu, "音色を貼り付け", self._tones.paste)
        menu.addSeparator()
        add(menu, "定番パターンを追加…", self._tracks.add_pattern)
        menu.addSeparator()
        add(menu, "開始位置をスナップの単位に揃える", actions.quantize, "Q")
        move = menu.addMenu("移動")
        for text, key, steps, semitones in (
            ("前へ", "Left", -1, 0), ("後ろへ", "Right", 1, 0),
            ("半音上へ", "Up", 0, 1), ("半音下へ", "Down", 0, -1),
            ("1オクターブ上へ", "Shift+Up", 0, 12), ("1オクターブ下へ", "Shift+Down", 0, -12),
        ):  # fmt: skip
            amounts = (steps, semitones)
            add(move, text, lambda amounts=amounts: actions.nudge(*amounts), key)

        menu = menus.addMenu("再生")
        self.play_action = add(menu, "▶ 再生", self.toggle_play, "Space")
        home = add(menu, "|◀ 先頭へ", self._go_home, "Ctrl+Space、Home")
        self.loop_action = toggle(menu, "ループ", lambda _: self._set_loop(), "L")
        self.compare_action = toggle(menu, "編集前の曲", self._compare, "C")
        menu.addSeparator()
        self.sound_action = toggle(menu, "編集した音符を鳴らす", lambda _: None, "")

        menu = menus.addMenu("表示")
        self.others_action = toggle(
            menu,
            "ほかのトラックの音符",
            lambda on: self._state.set_options(show_others=on),
            "",
        )
        add(menu, "曲全体の幅", self._roll.view.fit, "Ctrl+0")
        menu.addSeparator()
        add(menu, "次の曲", lambda: tabs.step(1), "Ctrl+Tab")
        add(menu, "前の曲", lambda: tabs.step(-1), "Ctrl+Shift+Tab")
        menu.addSeparator()
        self.light_action = add(menu, "ライトモード", lambda: self._set_theme("light"), "")
        self.dark_action = add(menu, "ダークモード", lambda: self._set_theme("dark"), "")
        themes = QActionGroup(self)
        for action in (self.light_action, self.dark_action):
            action.setCheckable(True)
            themes.addAction(action)
        menu.addSeparator()
        self.tips_action = toggle(menu, "TIPS を表示", self._set_tips, "")

        menu = menus.addMenu("ヘルプ")
        add(menu, "このソフトウェアについて", self.show_about)
        menu.addSeparator()
        add(menu, "マニュアル", self.show_manual)
        add(menu, "リリースノート", self.show_release_note)

        bar = QToolBar("操作")
        bar.setMovable(False)
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(bar)
        groups = (
            (self.new_action, self.open_action, self.save_action),
            (self.undo_action, self.redo_action),
            (self.play_action, home, self.loop_action, self.compare_action),
            (export,),
        )
        for group in groups:
            for action in group:
                bar.addAction(action)
                button = bar.widgetForAction(action)
                if isinstance(button, QToolButton):
                    # 押した後も、Space などを画面全体の操作に使う
                    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            bar.addSeparator()
        bar.addWidget(QLabel(" スナップ "))
        self._snap = QComboBox()
        self._snap.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for label, ticks in _SNAPS:
            self._snap.addItem(label, ticks)
        self._snap.currentIndexChanged.connect(
            lambda: self._state.set_options(snap=self._snap.currentData())
        )
        bar.addWidget(self._snap)
        bar.addWidget(QLabel("  全体音量 "))
        self._volume = QDoubleSpinBox(minimum=0, maximum=1, singleStep=0.05, decimals=3)
        self._volume.setKeyboardTracking(False)
        self._volume.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._volume.valueChanged.connect(self._set_volume)
        keep_keys(self._volume)
        self._volume.lineEdit().returnPressed.connect(self._roll.notes.setFocus)
        bar.addWidget(self._volume)
        bar.addSeparator()
        self._create_song_status(bar)
        escape = QAction(self)
        escape.setShortcut(QKeySequence("Esc"))
        escape.triggered.connect(self._cancel)
        self.addAction(escape)
        paste = QAction(self)
        paste.setShortcut(QKeySequence("Ctrl+V"))
        paste.triggered.connect(self._paste)
        self.addAction(paste)

    def _set_tips(self, on: bool) -> None:
        """メニューとチェックボックスのどちらから切り替えても、両方を揃える。"""
        Tips.set_enabled(on)
        self._settings.tips = on
        self.tips_action.setChecked(on)
        self._tips_box.setChecked(on)

    def _set_dual(self, dual: bool) -> None:
        self._settings.dual = dual
        self._state.set_dual(dual)

    def _set_theme(self, name: str) -> None:
        self._settings.theme = name
        apply_theme(name)
        self._show_theme()

    def _show_theme(self) -> None:
        """今の配色を、メニューの印と文字の色に反映する。"""
        dark = is_dark()
        self.dark_action.setChecked(dark)
        self.light_action.setChecked(not dark)
        self._notice.setStyleSheet(notice_style())
        # 枠や背景を付けるとボタンに見えるため、未保存の印は文字色だけで示す
        self._unsaved.setStyleSheet(unsaved_style() if self._session.editor.dirty else "")

    def _refresh_tables(self) -> None:
        """スタイルシートのある表は前の配色のまま残るため、設定し直して新しい色にする。"""
        for table in self.findChildren(QTableWidget):
            style = table.styleSheet()
            table.setStyleSheet("")
            table.setStyleSheet(style)

    def _create_song_status(self, bar: QToolBar) -> None:
        """編集中の曲を示す。ボタンと間違えないよう、見出しを付けて右端に離して置く。"""
        space = QWidget()
        space.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bar.addWidget(space)
        caption = QLabel("編集中の曲:")
        caption.setEnabled(False)
        bar.addWidget(caption)
        self._name = QLabel()
        self._name.setTextFormat(Qt.TextFormat.PlainText)
        self._name.setContentsMargins(6, 0, 10, 0)
        bar.addWidget(self._name)
        self._unsaved = QLabel()
        self._unsaved.setContentsMargins(0, 0, 10, 0)
        # 操作バーの部品は、対応する項目で表示を切り替える
        self._unsaved_mark = bar.addWidget(self._unsaved)

    def _create_status_bar(self) -> None:
        bar = self.statusBar()
        self._place, self._waiting = QLabel(), QLabel()
        self._peak, self._length = QLabel(), QLabel()
        bar.addWidget(self._place)
        bar.addWidget(self._waiting)
        bar.addPermanentWidget(self._peak)
        bar.addPermanentWidget(self._length)
        self._song_button = QPushButton("曲の設定…")
        self._song_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._song_button.clicked.connect(self.edit_song)
        bar.addPermanentWidget(self._song_button)
        self._tips_box = QCheckBox("TIPS")
        # 押した後も、Space などを画面全体の操作に使う
        self._tips_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._tips_box.toggled.connect(self._set_tips)
        bar.addPermanentWidget(self._tips_box)
        special = (
            (self._snap, SNAP), (self._volume, VOLUME), (self._tips_box, SWITCH),
            (self._song_button, SONG_BUTTON),
        )  # fmt: skip
        describe(self, special=special)
        describe_menus(self.menuBar())

    def _connect(self) -> None:
        state = self._state
        self._tabs.switching.connect(self._leave_song)
        self._tabs.switched.connect(self._show_session)
        self._tabs.updated.connect(self._show_update)
        self._tabs.noticed.connect(self._show_notice)
        self._tabs.menu_requested.connect(self._show_tab_menu)
        hints = QApplication.styleHints()
        hints.colorSchemeChanged.connect(self._show_theme)
        # 部品の色が変わり終えてから行う
        hints.colorSchemeChanged.connect(keep_accent, Qt.ConnectionType.QueuedConnection)
        hints.colorSchemeChanged.connect(self._refresh_tables, Qt.ConnectionType.QueuedConnection)
        self._roll.ruler.seek_requested.connect(self.seek)
        self._roll.keys.pressed.connect(self._press_key)
        self._roll.keys.released.connect(self._release)
        self._tones.pressed.connect(self._press_tone)
        self._tones.auditioned.connect(self._audition)
        self._tones.released.connect(self._release)
        self._tones.imported.connect(lambda name, path: self._session.set_tone(name, path))
        self._roll.notes.hovered.connect(self._show_hover)
        self._roll.notes.left.connect(self._show_position)
        state.mix_changed.connect(lambda: self._engine.set_mask(*state.mask))
        state.mix_changed.connect(self._roll.notes.refresh)
        state.span_changed.connect(lambda: self._engine.set_span(state.span))
        state.track_picked.connect(self._roll.view.show_track)
        self._tracks.mode_changed.connect(self._set_dual)
        self._tracks.play_requested.connect(self.play_alone)
        state.tick_changed.connect(self._show_position)
        state.sounded.connect(self._sound)
        state.refused.connect(self.notify)
        self._roll.view.changed.connect(lambda: self._engine.rest())

    def _restore(self) -> None:
        settings = self._settings
        for value, restore in (
            (settings.window, self.restoreGeometry),
            (settings.columns, self._columns.restoreState),
            (settings.left, self._left.restoreState),
            (settings.rows, self._roll.splitter.restoreState),
        ):
            if value:
                restore(QByteArray.fromBase64(value.encode("ascii", "ignore")))
        if not self.isMaximized():
            self._fit_screen(settings.width, settings.height)
        self.loop_action.setChecked(settings.loop)
        self._set_loop()
        self.sound_action.setChecked(settings.sound)
        self._set_tips(settings.tips)
        self._tracks.set_mode(settings.dual)
        self.others_action.setChecked(settings.others)
        self._state.set_options(show_others=settings.others)
        index = self._snap.findData(settings.snap)
        self._snap.setCurrentIndex(index if index >= 0 else self._snap.findData(120))
        # 選択が変わらなければ通知されないため、ここでも反映する
        self._state.set_options(snap=self._snap.currentData())

    def _fit_screen(self, width: int, height: int) -> None:
        """窓を、画素で指定した大きさにする。画面に収まらない場合だけ縮め、はみ出す位置を直す。"""
        screen = self.screen()
        area, ratio = screen.availableGeometry(), screen.devicePixelRatio()
        # 枠の大きさは表示するまで分からないため、標準の幅を見込む
        area.adjust(_FRAME, _TITLE_BAR, -_FRAME, -_FRAME)
        place = self.geometry()
        place.setWidth(min(max(round(width / ratio), 1), area.width()))
        place.setHeight(min(max(round(height / ratio), 1), area.height()))
        if not self._settings.window:
            place.moveCenter(area.center())
        place.moveRight(min(place.right(), area.right()))
        place.moveBottom(min(place.bottom(), area.bottom()))
        place.moveLeft(max(place.left(), area.left()))
        place.moveTop(max(place.top(), area.top()))
        self.setGeometry(place)

    # ---- 曲 ----

    def choose_song(self) -> None:
        folder = str(self._session.folder)
        names, _ = FileDialog.getOpenFileNames(self, "曲を開く", folder, file_filter("曲", SONG_EXTENSION))
        for name in names:
            self.open(Path(name))

    def open(self, path: Path) -> bool:
        return self._tabs.open(path)

    def recover(self) -> None:
        """前回の異常終了で残った控えがあれば、復旧するかを尋ねる。"""
        self._tabs.recover()

    def save_all(self) -> None:
        count = len(self._tabs.unsaved)
        if not count:
            self.notify("保存していない変更はありません。")
            return
        self._tabs.save_all()
        rest = self._tabs.unsaved
        message = f"{count - len(rest)} 曲を保存しました。"
        if rest:
            message += f"\n保存していない曲: {self._unsaved_names()}"
        self.notify(message, lasting=bool(rest))

    def duplicate_song(self) -> None:
        # 入力中の値を確定してから写す
        self._roll.notes.setFocus()
        self._tabs.duplicate()

    def open_location(self) -> None:
        """表示中の曲のフォルダを開く。"""
        path = self._session.path
        if path and not open_folder(path.parent):
            self.notify(f"フォルダを開けません: {path.parent}")

    def _show_tab_menu(self, position: QPoint) -> None:
        self._tab_menu().popup(position)

    def _tab_menu(self) -> QMenu:
        """タブの右クリックのメニューを作る。どの項目も、表示中の曲を対象とする。"""
        tabs, menu = self._tabs, QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        # 右側のキーは表示だけで、実際の割り当てはメニューバーの項目が持つ
        menu.addAction("保存\tCtrl+S", lambda: self._session.save())
        menu.addAction("別の曲フォルダに保存…\tCtrl+Shift+S", lambda: self._session.save_as())
        menu.addAction("複製", self.duplicate_song).setEnabled(tabs.can_duplicate)
        menu.addSeparator()
        menu.addAction("閉じる\tCtrl+W", lambda: tabs.close_song(tabs.current))
        others = menu.addAction("ほかのタブをすべて閉じる", tabs.close_others)
        others.setEnabled(len(tabs.sessions) > 1)
        menu.addSeparator()
        place = menu.addAction("ファイルの場所を開く", self.open_location)
        place.setEnabled(self._session.path is not None)
        return menu

    def _unsaved_names(self) -> str:
        return "、".join(f"「{item.editor.song['name']}」" for item in self._tabs.unsaved)

    def edit(
        self, operations: list[dict[str, Any]], tones: Sequence[Tone] = ()
    ) -> Edited | None:
        """操作を適用する。誤りがあれば、曲を変えずに理由を示す。"""
        try:
            return self._session.apply(operations, tones)
        except ContentError as error:
            path = operations[0].get("path", "") if operations else ""
            if path.endswith(".mode"):
                # 単音に切り替えられない原因の音符を選んで示す
                overlaps = (issue.details.get("value") for issue in error.issues)
                names = {
                    name for item in overlaps if isinstance(item, list | tuple) for name in item
                }
                self._state.select_track(path.partition(".")[0])
                self._state.select(names)
            self.notify(f"変更できません。{first_message(error)}", lasting=True)
            return None

    def preview(
        self,
        operations: list[dict[str, Any]],
        tones: Sequence[Tone] = (),
        span: tuple[int, int] | None = None,
        solo: str | None = None,
    ) -> str:
        """操作を、曲は変えずに試聴だけへ反映する。誤りがあれば理由を返す。"""
        content = self._session.editor.content
        if not operations:
            # 変えていない場合は、用意した音をそのまま使う
            if self._previewing:
                self._load_engine()
                self._engine.set_mask(*self._state.mask)
                self._engine.set_span(self._state.span)
            self._preview_span = None
            self._previewing = False
            return ""
        try:
            song, available = content.song, dict(content.tones)
            for tone in tones:
                song, available[tone.entry["id"]] = with_tone(song, tone), tone
            song = apply_operations(song, operations, available).song
        except ContentError as error:
            return first_message(error)
        self._previewing = True
        self._engine.load(song, available)
        if solo:
            # 試聴の途中で解除されて、ほかのトラックが鳴らないようにする
            self._state.set_alone(None)
            self._engine.set_mask((), {solo})
        else:
            self._engine.set_mask(*self._state.mask)
        self._preview_span = span
        self._engine.set_span(span or self._state.span)
        return ""

    def edit_song(self) -> None:
        dialog = SongDialog(self, self._state)
        while dialog.exec() == QDialog.DialogCode.Accepted:
            operations = dialog.operations()
            # 断られた場合は、入力を残して直せるようにする
            if not operations or self.edit(operations):
                return

    def show_about(self) -> None:
        software = self._load_software()
        if software:
            AboutDialog(self, software).exec()

    def show_manual(self) -> None:
        software = self._load_software()
        if software and not open_page(software.manual):
            self.notify(f"マニュアルを開けません: {software.manual}")

    def show_release_note(self) -> None:
        software = self._load_software()
        if software and not open_page(software.release_note):
            self.notify(f"リリースノートを開けません: {software.release_note}")

    def _load_software(self) -> Software | None:
        try:
            return load_software()
        except ValueError as error:
            self.notify(str(error))
            return None

    def export(self) -> None:
        path = self._session.suggested_path
        ExportDialog(self, self._session.editor.content, path, self._settings).exec()
        if self._settings.export_rate != self._engine.sample_rate:
            self._change_rate(self._settings.export_rate)

    def _set_volume(self, value: float) -> None:
        value = round(value, 4)
        if value != self._state.song["volume"]:
            self.edit([{"op": "set", "path": "volume", "value": value}])

    @property
    def _target(self) -> NoteActions | BarActions:
        """コピーや削除の対象。小節を選んでいる間は小節、それ以外は音符とする。"""
        return self._roll.bars if self._state.bars else self._actions

    def _paste(self) -> None:
        """マウスの位置から貼り付ける。タイムラインの外を指していれば、再生位置を使う。"""
        place = self._roll.pointed(QCursor.pos())
        if place is None:
            self._paste_at_playhead()
        elif self._state.bars:
            self._paste_bars(place[0])
        else:
            self._actions.paste_at(*place)

    def _paste_at_playhead(self) -> None:
        if self._state.bars:
            self._paste_bars(self._state.tick)
        else:
            self._actions.paste()

    def _paste_bars(self, tick: float) -> None:
        self._roll.bars.paste(self._state.meters.locate(int(tick))[0])

    def _select_all(self) -> None:
        # 小節を選んでいる間は、音符を編集しない
        if not self._state.bars:
            self._actions.select_all()

    def _delete(self) -> None:
        if self._state.bars:
            self._roll.bars.delete()
        elif self._state.point is not None:
            self._roll.changes.delete_point()
        else:
            self._actions.delete()

    def _check_disk(self) -> None:
        """すべての曲を調べる。操作の途中やダイアログの表示中は、終わるまで待つ。"""
        busy = QApplication.mouseButtons() != Qt.MouseButton.NoButton
        if busy or QApplication.activeModalWidget():
            return
        for session in list(self._tabs.sessions):
            # 未保存の変更をどうするかは、その曲を表示したときに尋ねる。AI の作業中は、終わるまで待つ
            session.check_disk(ask=session is self._session and not self._lock.active)

    # ---- AI の作業中 ----

    def _check_work(self) -> None:
        """AI の作業状態を画面に反映する。"""
        current = work.read()
        self._start_request.check(current)
        if current.state is not work.State.ACTIVE:
            if self._lock.active:
                self._unlock(current.state)
            return
        if not self._lock.active:
            if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
                # ドラッグの途中で止めると、離した操作が部品に届かない
                return
            self._engine.stop()
            self._release()
            self._state.clear_highlight()
            for session in self._tabs.sessions:
                if session.shown:
                    session.shown = replace(session.shown, highlighted=frozenset())
            self._lock.start()
        self._lock.show_work(current)

    def _release_lock(self) -> None:
        try:
            work.release()
        except IssueError as error:
            self._session.report("強制解除できませんでした。", error)
        self._check_work()

    def _unlock(self, state: work.State) -> None:
        self._lock.stop()
        self._roll.notes.setFocus()
        message = {
            work.State.RELEASED: "強制解除しました。AI は、作業を始め直すまで曲を変更できません。",
            work.State.EXPIRED: "AI の操作が途絶えたため、操作できるように戻しました。",
        }.get(state, "AI の作業が終わりました。")
        if self._state.highlighted:
            message += "変わった音符を枠で示しています。"
        others = [
            f"「{session.editor.song['name']}」"
            for session in self._tabs.sessions
            if session is not self._session and session.shown and session.shown.highlighted
        ]
        if others:
            message += f"ほかのタブの{'、'.join(others)}も変わっています。"
        # 曲の誤りなど、読むまで残す知らせは消さない
        if self._notice.isHidden() or self._notice_timer.isActive():
            self.notify(message)
        self._check_disk()

    def _leave_song(self) -> None:
        """別の曲を示す前に、入力を終え、今の曲の表示の状態を残す。"""
        # 入力中の値は、フォーカスを移すと今の曲で確定する
        self._roll.notes.setFocus()
        self._roll.cancel()
        self._tracks.cancel()
        self._engine.stop()
        self._release()
        session = self._session
        session.shown = self._state.shown(self._roll.view.place)
        lasting = not self._notice.isHidden() and not self._notice_timer.isActive()
        session.notice = self._notice.text() if lasting else ""

    def _show_session(self) -> None:
        """タブで選んだ曲を示す。前に示していた曲なら、選択と再生位置、表示範囲も戻す。"""
        session = self._session
        content, shown, notice = session.editor.content, session.shown, session.notice
        session.shown, session.notice = None, ""
        self._hide_notice()
        if shown:
            self._state.resume(content, shown)
        else:
            self._state.open(content)
        self._load_engine(reset=True)
        self._engine.set_loop(self.loop_action.isChecked())
        self._engine.set_span(self._state.span)
        if self._state.tick:
            self._engine.seek(self._state.tick)
        self._show_song()
        if shown:
            self._roll.view.restore(shown.place)
        else:
            self._roll.view.show_song()
        if notice:
            self.notify(notice, lasting=True)

    def _show_notice(self, session: Session, message: str, lasting: bool) -> None:
        """ほかのタブの曲の知らせには曲名を添え、そのタブを示したときにも出す。"""
        if session is not self._session:
            session.notice = message if lasting else session.notice
            message = f"「{session.editor.song['name']}」: {message}"
        self.notify(message, lasting)

    def _show_other(self, session: Session, update: Update) -> None:
        """表示していない曲の変化を、次に示すときのために残す。"""
        content, shown = session.editor.content, session.shown
        if update is Update.OPENED:
            session.shown = None
        elif update is Update.RELOADED and shown:
            difference = compare(shown.content.song, content.song)
            before = shown.highlighted if self._lock.active else frozenset()
            session.shown = replace(
                shown, content=content, highlighted=difference.changed | before
            )
            self._show_difference(session, difference)
        elif update is Update.SAVED and session.path:
            self._settings.opened(session.path)

    def _show_update(self, session: Session, update: Update) -> None:
        """編集、読み直し、保存の結果を画面と試聴に反映する。"""
        if session is not self._session:
            self._show_other(session, update)
            return
        content = session.editor.content
        if update is Update.OPENED:
            session.shown = None
            if session.path:
                self._settings.opened(session.path)
            self._show_session()
            return
        if update is Update.RELOADED:
            difference = self._state.reload(content, keep=self._lock.active)
            self._show_difference(session, difference)
        elif update is Update.EDITED:
            self._state.update(content)
            if not self._notice_timer.isActive():
                self._hide_notice()
        else:
            # 音符は変わらないため、更新番号だけを反映する
            self._state.content = content
            assert session.path
            self._settings.opened(session.path)
            self.notify("保存しました。")
        if update is not Update.SAVED:
            self._load_engine()
            if self._state.tick > self._state.end and not self._engine.status().playing:
                self._engine.seek(self._state.end)
        self._show_song()

    def _show_difference(self, session: Session, difference: Difference) -> None:
        counts = (
            ("追加", difference.added), ("変更", difference.edited), ("削除", difference.removed),
        )  # fmt: skip
        parts = [f"{label} {count}" for label, count in counts if count]
        detail = f"（音符: {'、'.join(parts)}）" if parts else ""
        messages = [f"曲が外部で更新されたため、読み直しました{detail}。"]
        messages += [issue.message for issue in session.editor.content.problems.values()]
        self._show_notice(session, "\n".join(messages), len(messages) > 1)

    def _fill_recent(self) -> None:
        self._recent.clear()
        for name in self._settings.recent:
            path = Path(name)
            action = self._recent.addAction(f"{path.name}　{path.parent}")
            action.triggered.connect(lambda _=False, path=path: self.open(path))
        if not self._settings.recent:
            self._recent.addAction("最近使った曲はありません").setEnabled(False)

    # ---- 試聴 ----

    def toggle_play(self) -> bool:
        stopping = self._engine.status().playing
        if stopping:
            self._engine.stop()
        else:
            self._state.set_alone(None)
            self._start()
        self._refresh_playback()
        # 止めた直後は、音が消えるまで再生中のままになる
        return not stopping and self._engine.status().playing

    def play_alone(self, track: str) -> None:
        """1 つのトラックだけを、止めるまで鳴らす。再生中なら、止めずに切り替える。"""
        self._state.set_alone(track)
        if not self._engine.status().playing:
            self._start()
        self._refresh_playback()

    def _start(self) -> None:
        """今の位置から再生する。範囲の外か曲末にあれば、始めに戻す。"""
        if self._open_device():
            span = self._preview_span or self._state.span
            if span and not span[0] <= self._state.tick < span[1]:
                self._engine.seek(span[0])
            elif not span and self._state.tick >= self._state.end:
                self._engine.seek(0)
            self._following = True
            self._engine.play()

    def seek(self, tick: float) -> None:
        self._engine.seek(tick)
        self._state.set_tick(tick)
        self._roll.view.follow(tick)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ShortcutOverride:
            assert isinstance(event, QKeyEvent)
            # 保存や元に戻すの前に、変えている途中のテンポを確定する
            self._roll.corner.tempo.flush()
            if self._arrow(event):
                # 音符の移動に使わず、keyPressEvent で受け取る
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        move = self._arrow(event)
        if move:
            move()
        else:
            super().keyPressEvent(event)

    def _arrow(self, event: QKeyEvent) -> Callable[[], object] | None:
        """マウスの位置に合わせた、矢印キーの動作を返す。なければ、音符の移動に任せる。"""
        if event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            return None
        vertical = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
        horizontal = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key())
        place, view, repeated = QCursor.pos(), self._roll.view, event.isAutoRepeat()
        if vertical:
            for panel in (self._tracks, self._tones):
                if panel.can_step(place):
                    return lambda: panel.step(vertical)
        if self._state.selected or not self._roll.covers(place):
            return None
        if vertical:
            return lambda: view.step_octave(vertical, repeated)
        return (lambda: view.step_bar(horizontal, repeated)) if horizontal else None

    def _go_home(self) -> None:
        """範囲を選んでいれば範囲の先頭へ、なければ曲頭へ移す。"""
        span = self._state.span
        self.seek(float(span[0]) if span else 0.0)

    def _set_loop(self) -> None:
        self._engine.set_loop(self.loop_action.isChecked())

    def _press_key(self, pitch: int) -> None:
        track = self._state.input_track(pitch)
        if track and self._open_device():
            self._engine.press(track, pitch)

    def _press_tone(self, name: str) -> None:
        tone = self._state.content.tones.get(name)
        if tone:
            self._audition(tone)

    def _audition(self, tone: Tone) -> None:
        if self._open_device():
            self._engine.preview(tone)

    def _release(self) -> None:
        self._engine.release()

    def _sound(self, pitch: int) -> None:
        """編集した音符を短く鳴らす。再生中は、曲の音を優先する。"""
        if self.sound_action.isChecked() and not self._engine.status().playing:
            try:
                self._device.open()
            except PlaybackError:
                # 編集のたびに知らせると、作業の妨げになる
                return
            self._engine.press(self._state.track_id or "", pitch)
            self._sound_timer.start()

    def _compare(self, original: bool) -> None:
        """今の曲と編集前の曲を、同じ再生位置で切り替える。画面の表示は変えない。"""
        self._comparing = original
        editor = self._session.editor
        content = editor.original if original else editor.content
        self._engine.load(content.song, content.tones)

    def _load_engine(self, reset: bool = False) -> None:
        """編集した曲を試聴に反映する。聞き比べの途中なら、今の曲に戻す。"""
        if self._comparing:
            self._comparing = False
            self.compare_action.blockSignals(True)
            self.compare_action.setChecked(False)
            self.compare_action.blockSignals(False)
        content = self._session.editor.content
        self._engine.load(content.song, content.tones, reset=reset)

    def _change_rate(self, rate: int) -> None:
        """書き出しと同じサンプルレートで試聴する。"""
        tick = self._state.tick
        self._device.close()
        self._engine.close()
        self._engine = Engine(rate)
        self._device = Device(self._engine)
        self._load_engine(reset=True)
        self._engine.set_loop(self.loop_action.isChecked())
        self._engine.set_mask(*self._state.mask)
        self._engine.set_span(self._state.span)
        self._engine.seek(tick)

    def _open_device(self) -> bool:
        try:
            self._device.open()
        except PlaybackError as error:
            self.notify(f"{error}\n表示とファイルの書き出しは、このまま使えます。", lasting=True)
            return False
        return True

    def _refresh_playback(self) -> None:
        if not self._device.poll():
            self._engine.halt()
            self.notify("再生機器を使えなくなったため、停止しました。", lasting=True)
        status = self._engine.status()
        self._timer.setInterval(_PLAY_INTERVAL if status.playing else _IDLE_INTERVAL)
        self.play_action.setText("■ 停止" if status.playing else "▶ 再生")
        if not status.playing:
            self._state.set_alone(None)
        self._waiting.setText("　音を用意しています…" if status.waiting else "")
        before = self._state.tick
        self._state.set_tick(status.tick)
        if status.playing and status.tick != before:
            self._follow(before, status.tick)
        self._show_peak(status.peak, status.progress)
        if self._engine.failure and self._engine.failure != self._failure:
            self.notify(f"音を作れませんでした。{self._engine.failure}", lasting=True)
        self._failure = self._engine.failure

    def _follow(self, before: float, after: float) -> None:
        """再生位置が見えている間だけ追う。別の場所を見ている場合は動かさない。"""
        view = self._roll.view
        shown = view.tick <= before <= view.tick + view.ticks
        if self._following or shown:
            view.follow(after)
        self._following = False

    # ---- 表示 ----

    def notify(self, message: str, lasting: bool = False) -> None:
        """操作バーの下に知らせる。lasting でなければ、しばらくして消す。"""
        self._notice.setText(message)
        self._notice.show()
        if lasting:
            self._notice_timer.stop()
        else:
            self._notice_timer.start()

    def _hide_notice(self) -> None:
        self._notice_timer.stop()
        self._notice.hide()

    def _show_song(self) -> None:
        song, path, editor = self._state.song, self._session.path, self._session.editor
        # 起動した直後と同じ内容なら、新しく作り直す意味がない
        self.new_action.setEnabled(not self._session.untouched)
        self.duplicate_action.setEnabled(self._tabs.can_duplicate)
        self.undo_action.setEnabled(editor.can_undo)
        self.redo_action.setEnabled(editor.can_redo)
        # 新しく作った曲や、何も変えていない曲には、比べる曲がない
        original = editor.original.song
        self.compare_action.setEnabled(
            not same_song(song, original) and any(track["notes"] for track in original["tracks"])
        )
        self._volume.blockSignals(True)
        self._volume.setValue(song["volume"])
        self._volume.blockSignals(False)
        mark = "*" if editor.dirty else ""
        self.setWindowTitle(f"{mark}{song['name']} - {TITLE}")
        state = "● 未保存の変更あり" if mark else ""
        detail = f"{path}\n更新番号 {editor.revision}"
        if path is None:
            state = "● まだ保存していない曲" if mark else "まだ保存していない曲"
            detail = "「保存」を押すと、保存先を選べます。AI は、保存した曲だけを編集できます。"
        metrics = self._name.fontMetrics()
        self._name.setText(
            metrics.elidedText(song["name"], Qt.TextElideMode.ElideMiddle, _NAME_WIDTH)
        )
        self._unsaved.setText(state)
        self._show_theme()
        self._unsaved.setEnabled(bool(mark))
        self._unsaved_mark.setVisible(bool(state))
        self._name.setToolTip(f"{song['name']}\n{detail}")
        self._unsaved.setToolTip(detail)
        seconds = self._state.tempos.seconds(self._state.end)
        self._length.setText(f"長さ {int(seconds) // 60}:{seconds % 60:04.1f}")
        self._show_position()

    def _show_peak(self, peak: float | None, progress: float) -> None:
        if peak is None:
            self._peak.setText(f"最大振幅を調べています {progress:.0%}　")
            self._peak.setStyleSheet("")
            return
        level = decibels(peak)
        limit = safe_volume(self._state.song["volume"], peak)
        text = "最大振幅 無音" if level is None else f"最大振幅 {level:.1f} dB"
        if limit is not None:
            text += f"　音割れしています（全体音量 {limit:g} 以下で収まります）"
        self._peak.setText(text + "　")
        self._peak.setStyleSheet("color: #e5484d;" if limit is not None else "")

    def _show_position(self) -> None:
        self._place.setText(f"再生位置 {self._text(self._state.tick)}")

    def _show_hover(self, tick: float, pitch: int) -> None:
        self._place.setText(f"{self._text(tick)}　{note_name(pitch)}（{pitch}）")

    def _text(self, tick: float) -> str:
        return self._state.meters.text(max(0, int(tick)))

    # ---- 窓の操作 ----

    def _cancel(self) -> None:
        """ドラッグや入力の取りやめ、選択の解除、停止、範囲の解除の順に、当てはまるものを行う。"""
        self._state.clear_highlight()
        focused = QApplication.focusWidget()
        if self._roll.cancel() or self._tracks.cancel():
            return
        if isinstance(focused, QLineEdit | QAbstractSpinBox):
            self._values.show_values()
            self._roll.notes.setFocus()
        elif self._state.bars:
            self._state.set_bars(None)
        elif self._state.selected or self._state.point is not None:
            self._state.select(())
        elif self._engine.status().playing:
            self._engine.stop()
        elif self._state.span:
            self._state.set_span(None)
        else:
            self._hide_notice()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if any(self._dropped(event)):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        songs, tones = self._dropped(event)
        if not songs and not tones:
            return
        event.acceptProposedAction()
        # 落とした側の処理を待たせないよう、後で開く
        if songs:
            QTimer.singleShot(0, lambda: [self.open(path) for path in songs])
        else:
            QTimer.singleShot(0, lambda: self._tones.register_files(tones))

    def _dropped(self, event: QDragEnterEvent | QDropEvent) -> tuple[list[Path], list[Path]]:
        """落とされたファイルのうち、曲と音色を返す。"""
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls()]
        songs = [path for path in paths if path.name.endswith(SONG_EXTENSION)]
        return songs, [path for path in paths if path.name.endswith(TONE_EXTENSION)]

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._shown:
            # 表示する範囲は、部品の大きさが決まってからでないと合わせられない
            self._shown = True
            QTimer.singleShot(0, self._roll.view.show_song)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._lock.fit()

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._tabs.confirm_leaving():
            event.ignore()
            return
        self._tabs.close_all()
        settings = self._settings
        # 最大化して閉じた場合は、元に戻したときの大きさを残す
        size = self.normalGeometry().size() if self.isMaximized() else self.size()
        ratio = self.devicePixelRatio()
        settings.width = round(size.width() * ratio)
        settings.height = round(size.height() * ratio)
        for name, value in (
            ("window", self.saveGeometry()),
            ("columns", self._columns.saveState()),
            ("left", self._left.saveState()),
            ("rows", self._roll.splitter.saveState()),
        ):
            setattr(settings, name, value.toBase64().toStdString())
        settings.loop = self.loop_action.isChecked()
        settings.sound = self.sound_action.isChecked()
        settings.others = self.others_action.isChecked()
        settings.snap = self._snap.currentData()
        save_settings(settings)
        self._timer.stop()
        self._disk_timer.stop()
        self._work_timer.stop()
        self._start_request.stop()
        self._lock.stop()
        self._device.close()
        self._engine.close()
        super().closeEvent(event)
