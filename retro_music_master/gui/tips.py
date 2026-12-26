"""ボタンや入力欄の説明（TIPS）を、マウスを重ねた瞬間に示す。

Qt 標準のツールチップは表示が遅れ、消えるまで下の部品への操作も受け止める。
そのため、マウスを妨げない専用の表示を使う。部品の説明は、主にこのファイルに置く。
"""

from collections.abc import Iterable, Mapping

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QHelpEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLabel,
    QLineEdit,
    QMenu,
    QMenuBar,
    QToolButton,
    QToolTip,
    QWidget,
)
from shiboken6 import isValid

# 説明文、または（説明文、使えないときの理由）
Entry = str | tuple[str, str]

_SHOW_TIME = 12000
_CONTROLS = (QAbstractButton, QComboBox, QLineEdit, QAbstractSpinBox)
_HIDING = {
    QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel,
    QEvent.Type.KeyPress,
}  # fmt: skip
_CHANGING = {
    QEvent.Type.ToolTipChange, QEvent.Type.EnabledChange, QEvent.Type.DynamicPropertyChange,
}  # fmt: skip
_LABEL = "tips"

COMMON: dict[str, Entry] = {
    "OK": "入力した内容で決めて、この画面を閉じます",
    "閉じる": "この画面を閉じます（Esc）",
    "Close": "この画面を閉じます（Esc）",
    "Cancel": "何も変えずに閉じます（Esc）",
    "キャンセル": "何も変えずに閉じます（Esc）",
    "ライセンス全文": "MIT ライセンスの全文を表示します",
}
# メニューの項目と、同じ操作のボタン。キーは、main_window.py で添える
ACTIONS: dict[str, Entry] = {
    "新規": ("新しい曲を作ります", "すでに新しい曲です"),
    "開く…": "曲のファイルを選んで、新しいタブで開きます",
    "保存": "表示中の曲を保存します",
    "すべて保存": "開いている曲のうち、変化があったものをすべて保存します",
    "曲を複製": (
        "表示中の曲の複製を、新しいタブに作ります",
        "新しい曲のまま何も変えていないか、開ける曲数の上限に達しています",
    ),
    "曲を閉じる": "表示中の曲を閉じます。ほかの曲は開いたままにします",
    "別の曲フォルダに保存…": "別の名前や場所の曲フォルダとして保存します",
    "書き出し…": "曲を WAV、Ogg、MIDI のファイルにします",
    "曲の設定…": "曲名、メモ、全体音量、曲末、最大時間、エコーなどの効果を変えます",
    "終了": "RetroMusicMaster を閉じます",
    "元に戻す": ("直前の操作を取り消します", "取り消せる操作がありません"),
    "やり直し": ("取り消した操作をもう一度行います", "やり直せる操作がありません"),
    "切り取り": "選んだ音符か小節をコピーしてから消します",
    "コピー": "選んだ音符か小節をコピーします",
    "再生位置へ貼り付け": "コピーした音符か小節を、再生位置に貼り付けます。Ctrl+V では、マウスの位置に貼り付けます",
    "直後へ複製": "選んだ音符か小節を、すぐ後ろに複製します",
    "削除": "選んだ音符、小節、曲線の点を消します",
    "トラックをコピー": "選択したトラックを、音符と音色ごとコピーします",
    "トラックを貼り付け": "コピーしたトラックを加えます。同じ音色がなければ、音色も加えます",
    "音色をコピー": "選択した音色をコピーします",
    "音色を貼り付け": "コピーした音色を登録します",
    "すべての音符を選択": "選んでいるトラックの音符を、すべて選びます",
    "定番パターンを追加…": "ジャンル別のドラムの型を選んで、トラックに加えます",
    "開始位置をスナップの単位に揃える": "選んだ音符の始まりを、操作バーの「スナップ」の単位に揃えます",
    "前へ": "選んだ音符を、スナップの単位だけ前へ動かします",
    "後ろへ": "選んだ音符を、スナップの単位だけ後ろへ動かします",
    "半音上へ": "選んだ音符を、半音高くします",
    "半音下へ": "選んだ音符を、半音低くします",
    "1オクターブ上へ": "選んだ音符を、1 オクターブ高くします",
    "1オクターブ下へ": "選んだ音符を、1 オクターブ低くします",
    "▶ 再生": "再生位置から鳴らします。再生中に押すと止めます",
    "|◀ 先頭へ": "再生位置を曲の始めに戻します。範囲を選んでいれば、範囲の始めに戻します",
    "ループ": "曲や、選んだ範囲を繰り返して再生します",
    "編集前の曲": (
        "開いた時点か、AI の更新を読み込んだ時点の曲に切り替えて、今の曲と聞き比べます",
        "曲を変えていないか、比べる曲がありません",
    ),
    "編集した音符を鳴らす": "音符を加えたり動かしたりしたときに、その音を短く鳴らします",
    "ほかのトラックの音符": "選んでいないトラックの音符も、薄く表示します",
    "曲全体の幅": "曲の始めから終わりまでが見える幅にします",
    "次の曲": "右のタブの曲に切り替えます",
    "前の曲": "左のタブの曲に切り替えます",
    "ライトモード": "明るい配色にします",
    "ダークモード": "暗い配色にします",
    "TIPS を表示": "マウスを重ねた部品の説明を表示します",
    "このソフトウェアについて": "版、作者、ライセンスを表示します",
    "マニュアル": "マニュアルをブラウザーで開きます",
    "リリースノート": "更新の内容をブラウザーで開きます",
}
CLOSE_TAB = "この曲を閉じます"
SNAP = "音符の位置や長さを揃える単位です。「なし」なら、自由な位置に置けます"
VOLUME = "曲全体の音量です。音割れするときは、下に示す値以下にします"
SONG_BUTTON = "曲名、メモ、全体音量、曲末、最大時間、エコーなどの効果を変えます"
SWITCH = "この説明の表示を切り替えます"
TEMPO = (
    "再生位置で使っているテンポです。ホイールを回すと、1 ずつ変えられます\n"
    "ダブルクリックすると、数値で入力できます"
)
TEMPO_DOWN: Entry = ("テンポを 1 下げます。押し続けると、続けて下がります", "最も遅いテンポです")
TEMPO_UP: Entry = ("テンポを 1 上げます。押し続けると、続けて上がります", "最も速いテンポです")
KINDS = "下の欄で編集する変化を選びます\n⚠ の付いた変化は、今の音色では反映されません"
LOCK: dict[str, Entry] = {
    "強制解除": "AI の作業を待たずに、画面の操作を取り戻します。押すと確認します",
    "解除する": "操作を取り戻します。続きの作業をしている AI は、次の変更で止まります",
    "やめる": "解除せずに、AI の作業を待ちます",
}
_NO_TRACK = "トラックがありません"
MODE = (
    "編集するトラックの選び方です\n"
    "「音色＆ドラム」では、音色とドラムのトラックを 1 つずつ選び、重ねて編集します\n"
    "ドラムを割り当てた鍵の行はドラム、ほかの行は音色のトラックに入力します"
)
TRACKS: dict[str, Entry] = {
    "＋ 追加": "音色のトラック、ドラムのトラック、定番パターンを加えます",
    "複製": ("選択したトラックを、音符ごと複製します", _NO_TRACK),
    "削除": ("選択したトラックを、音符ごと削除します", _NO_TRACK),
    "▲": ("選択したトラックを、一つ上へ動かします", _NO_TRACK),
    "▼": ("選択したトラックを、一つ下へ動かします", _NO_TRACK),
    "消音": "このトラックの音を消します。試聴だけに効き、曲には影響しません",
    "単独": "このトラックだけを鳴らします。試聴だけに効き、曲には影響しません",
}
_NO_TONE = "登録した音色がありません"
TONES: dict[str, Entry] = {
    "＋ 登録": "標準の音色、プリセット音色、音色 JSON から選んで登録します",
    "差し替え…": ("選択した音色を、割り当てを保って差し替えます", _NO_TONE),
    "削除": ("選択した音色の登録をやめます。使用中なら削除できません", _NO_TONE),
    "名前…": ("選択した音色の表示名を変えます。音色 ID と割り当ては変わりません", _NO_TONE),
    "♪": ("押している間、A4 の音を鳴らします", "音色のファイルを読めません"),
}
GLIDE = "前の音の高さから滑る時間（tick）です。0 なら滑りません"
GLIDE_FROM = (
    "滑り始める高さです。音名か番号で入力します\n"
    "空なら、前の音符の高さから滑ります（単音のトラックだけ）"
)
LEGATO = "前の音を鳴らし直さずにつなぎます。単音のトラックで、隣り合う音符に使います"
VALUES: dict[str, str] = {
    "start": "音符の始まりです。「小節:拍:tick」で入力します",
    "length": "音符の長さ（tick）です。4 分音符は 480 です",
    "pitch": "音の高さです。C4 のような音名か、番号で入力します",
    "velocity": "音の強さです。大きいほど強い音になります",
    "ticks": "選んだ音符を、まとめて前後に動かす量（tick）です。負の値なら前へ動きます",
    "semitones": "選んだ音符を、まとめて上下に動かす量（半音）です",
    "change": "選んだ音符の強さを、まとめて増減する量です",
    "place": "点の位置です。「小節:拍:tick」で入力します",
    "value": "点の値です。変化の種類によって、使える範囲が変わります",
    "join": "この点から次の点までの変わり方です",
}
PLAY = "再生しながら値を変えて、音を確かめます。再生中に押すと止めます"
EFFECTS: dict[str, str] = {
    "echo": "このトラックの音を、エコーに送る量です",
    "reverb": "このトラックの音を、リバーブに送る量です",
    "chorus": "このトラックの音を、コーラスに送る量です",
    "vibrato_rate": "ビブラートで、1 秒あたりに揺れる回数です",
    "vibrato_delay": "鳴り始めてから、ビブラートで揺れ始めるまでの時間です",
    "echo_settings.time": "エコーが返ってくる間隔です。4 分音符は 480 です",
    "echo_settings.feedback": "次のエコーに残る音の割合です。大きいほど、小さくなりにくくなります",
    "echo_settings.repeats": "エコーを繰り返す回数です",
    "reverb_settings.time": "響きが消えるまでの長さです",
    "reverb_settings.brightness": "響きの明るさです。大きいほど、高い音が残ります",
    "chorus_settings.rate": "音を揺らす速さです",
    "chorus_settings.depth": "音を揺らす幅です。大きいほど、広がりが強くなります",
}
SONG: dict[str, Entry] = {
    "name": "曲の名前です。ファイル名は変わりません",
    "volume": "曲全体の音量です。音割れするときは小さくします",
    "automatic": "曲の終わりを、音符に合わせて自動で決めます",
    "length": ("曲の終わりの位置です。ループするときは、ここからループ開始点に戻ります", "曲末を自動で決めています"),
    "maximum": "曲の長さの上限です。これより長くなる音符や曲末は、置けなくなります（1～20 分）",
}
FOLDER: dict[str, str] = {
    "name": "曲の名前です。あとから変えられます",
    "parent_folder": "この中に、曲のフォルダを作ります",
    "folder_name": "フォルダとファイルの名前です。自分で変えるまでは、曲名に合わせます",
}
FOLDER_OK: Entry = ("この内容で曲のフォルダを作ります", "曲名か、曲フォルダ名が使えません")
BROWSE = "場所を選ぶ画面を開きます"
METER: dict[str, str] = {"count": "1 小節に入る拍の数です", "units": "1 拍とする音符の長さです"}
KEYS: dict[str, Entry] = {
    "鍵を追加": "まだ割り当てていない鍵を加えます",
    "選択した鍵を削除": "一覧で選んだ鍵の割り当てを消します",
}
KEY_CELLS = (
    "ピアノロールで、この音を置く鍵です",
    "この鍵で鳴らす音色です",
    "音色を鳴らす高さです。変えると、太鼓などの高さが変わります",
    "この鍵の音量です",
)
PATTERN: dict[str, Entry] = {
    "source": "ドラムを鳴らす音源を選びます",
    "genre": "型のジャンルを選びます",
    "pattern": "加えるドラムの型を選びます",
    "bar": "型を置き始める小節です",
    "bars": "型を繰り返して埋める小節の数です",
    "track": "新しいトラックに加えるか、今あるドラムのトラックに加えるかを選びます",
    "replace": ("加える範囲にある音符を、先に消します", "新しいトラックには、消す音符がありません"),
    "alone": "試聴のときに、ほかのトラックの音を消します",
    "_ok": ("選んだ型をトラックに加えます", "この設定では加えられません。画面の説明を確かめてください"),
}
EXPORT: dict[str, str] = {
    "kind": "書き出すファイルの形式を選びます",
    "purpose": "ゲームで繰り返す音声か、決めた回数で終わる音声かを選びます",
    "loops": "曲を繰り返す回数です",
    "fade": "最後に少しずつ小さくする時間です",
    "rate": "1 秒あたりの標本の数です。高いほど、高い音まで残ります",
    "quality": "Ogg の音質です。大きいほど高音質で、ファイルが大きくなります",
    "path": "書き出すファイルの場所と名前です",
}
RUNNING = "書き出しています"
EXPORT_START: Entry = ("この設定で書き出します", "書き出しの途中か、この形式を使えません")
EXPORT_STOP = "この画面を閉じます。書き出している間は、書き出しを中止します（Esc）"


class Tips(QObject):
    """すべての画面で共通の説明表示。"""

    enabled = True
    _shared: "Tips | None" = None

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._target: QObject | None = None
        self._label: QLabel | None = None
        self._timer = QTimer(self, singleShot=True, interval=_SHOW_TIME)
        self._timer.timeout.connect(self.hide)
        application = QApplication.instance()
        assert isinstance(application, QGuiApplication)
        application.applicationStateChanged.connect(self._follow_application)

    @classmethod
    def shared(cls) -> "Tips":
        if cls._shared is None or not isValid(cls._shared):
            application = QApplication.instance()
            assert application
            cls._shared = cls(application)
        return cls._shared

    @classmethod
    def set_enabled(cls, enabled: bool) -> None:
        cls.enabled = enabled
        if not enabled:
            cls.shared().hide()

    def _follow_application(self, state: Qt.ApplicationState) -> None:
        if state != Qt.ApplicationState.ApplicationActive:
            self.hide()

    def eventFilter(self, target: QObject, event: QEvent) -> bool:
        kind = event.type()
        if isinstance(target, QMenu):
            if kind == QEvent.Type.ToolTip:
                assert isinstance(event, QHelpEvent)
                action = target.actionAt(event.pos())
                text = action_message(action) if Tips.enabled and action else ""
                QToolTip.showText(event.globalPos(), text, target)
            return kind == QEvent.Type.ToolTip
        if kind == QEvent.Type.ToolTip:
            # 広い操作領域では、操作の邪魔にならないよう、止まったときに標準の表示を使う
            return not (Tips.enabled and target.property("area"))
        if kind == QEvent.Type.Enter:
            if isinstance(target, QWidget) and not target.property("area"):
                self.show(target)
        elif target is self._target:
            if kind in _HIDING:
                self.hide()
            elif kind in _CHANGING and isinstance(target, QWidget):
                self.show(target)
        return False

    def show(self, target: QWidget) -> None:
        self.hide()
        text = message(target)
        # 他のアプリの使用中にダイアログの説明を出すと、Windows が主画面をダイアログの手前へ
        # 移してしまう。ダイアログが隠れたり点滅したりするため、出さない
        if not Tips.enabled or not text or not _active():
            return
        label = _label_of(target.window())
        label.setText(text)
        label.adjustSize()
        area, size = target.screen().availableGeometry(), label.size()
        place = target.mapToGlobal(QPoint(0, target.height() + 3))
        if place.y() + size.height() > area.bottom():
            place = target.mapToGlobal(QPoint(0, -size.height() - 3))
        place.setX(max(area.left(), min(place.x(), area.right() - size.width())))
        place.setY(max(area.top(), place.y()))
        label.move(place)
        label.show()
        label.raise_()
        self._target, self._label = target, label
        self._timer.start()

    def hide(self) -> None:
        # ダイアログごと消えた場合は、表示も先に消えている
        if self._label is not None and isValid(self._label):
            self._label.hide()
        self._target = self._label = None
        self._timer.stop()


def _active() -> bool:
    return QGuiApplication.applicationState() == Qt.ApplicationState.ApplicationActive


def _label_of(window: QWidget) -> QLabel:
    """画面ごとの表示を返す。画面と一緒に消えるよう、画面の子にする。"""
    options = Qt.FindChildOption.FindDirectChildrenOnly
    label = window.findChild(QLabel, _LABEL, options)
    if label is None:
        kind = Qt.WindowType
        label = QLabel(
            window, kind.ToolTip | kind.WindowTransparentForInput | kind.WindowDoesNotAcceptFocus
        )
        label.setObjectName(_LABEL)
        label.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setStyleSheet(
            "background: #283548; color: #f2f7fc; border: 1px solid #48d9be; padding: 5px 8px;"
        )
    return label


def message(widget: QWidget) -> str:
    """説明に、使えない場合だけ理由を添える。"""
    text = widget.toolTip()
    action = widget.defaultAction() if isinstance(widget, QToolButton) else None
    reason = (action or widget).property("off_reason")
    return f"{text}\n今は使えません: {reason}" if reason and not widget.isEnabled() else text


def action_message(action: QAction) -> str:
    """メニューの項目の説明を返す。説明を付けていない項目は空とする。"""
    text = action.toolTip()
    # Qt は、説明がなければ項目名を返す
    if text == action.text().replace("&", "").removesuffix("…"):
        return ""
    reason = action.property("off_reason")
    return f"{text}\n今は使えません: {reason}" if reason and not action.isEnabled() else text


def describe_menus(bar: QMenuBar) -> None:
    for menu in bar.findChildren(QMenu):
        menu.installEventFilter(Tips.shared())


def put(widget: QWidget, entry: Entry) -> None:
    text, reason = entry if isinstance(entry, tuple) else (entry, "")
    widget.setToolTip(text)
    widget.setProperty("off_reason", reason)
    widget.setProperty("area", False)


def named(owner: QWidget, table: Mapping[str, Entry]) -> list[tuple[QWidget, Entry]]:
    """owner の属性の名前で書いた説明を、describe に渡す形にする。"""
    return [(getattr(owner, name), entry) for name, entry in table.items()]


def describe(
    root: QWidget,
    table: Mapping[str, Entry] | None = None,
    special: Iterable[tuple[QWidget, Entry]] = (),
) -> None:
    """root の中の部品に、ボタンの文字と一致する説明を付ける。

    部品を作り直すたびに呼んでよい。表にない部品は、元の説明をそのまま使う。
    """
    table = {**COMMON, **(table or {})}
    tips = Tips.shared()
    for widget in root.findChildren(QWidget):
        if isinstance(widget, _CONTROLS):
            shown = widget.text() if isinstance(widget, QAbstractButton) else ""
            entry = table.get(shown.replace("&", ""))
            if entry:
                put(widget, entry)
        elif widget.property("area") is None and not isinstance(widget, QLabel):
            # 図や表など、マウスで操作する広い部品
            widget.setProperty("area", True)
        if widget.toolTip() and not isinstance(widget, QLabel):
            widget.installEventFilter(tips)
    # 文字だけでは区別できない部品は、個別の説明を優先する
    for widget, entry in special:
        put(widget, entry)
        widget.installEventFilter(tips)
