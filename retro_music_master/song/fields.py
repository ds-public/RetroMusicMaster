"""曲 JSON の項目の定義。検証、初期値、一覧表示で共通に使う。"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from retro_synth.fields import SOURCES
from retro_synth.fields import Number as EngineNumber

from retro_music_master.song.pitch import HIGHEST_NOTE, LOWEST_NOTE

FORMAT = "retro_music_master"
VERSION = 2
# 読み込める版。古い版は、加わった項目を初期値で補う
READABLE_VERSIONS = (1, 2)

# 曲ごとの最大時間（分）に指定できる上限
MAXIMUM_MINUTES = 20
MAXIMUM_SECONDS = MAXIMUM_MINUTES * 60
MAXIMUM_NOTE_SECONDS = 60
MAXIMUM_TRACKS = 16
MAXIMUM_NOTES = 100_000
MAXIMUM_TONES = 64
MAXIMUM_CHANGES = 1000
MAXIMUM_POINTS = 10_000
# 最も速いテンポで、曲の長さの上限に達する位置
MAXIMUM_TICK = 3_840_000
_MAXIMUM_COUNTER = 2**53 - 1

# default に指定すると、初期値のない必須の項目になる
REQUIRED = object()


@dataclass(frozen=True)
class Number:
    """数値。kind が position なら小節・拍、pitch なら音名の入力も認める。"""

    minimum: float
    maximum: float
    default: Any
    label: str
    integer: bool = False
    digits: int = 4
    optional: bool = False
    kind: str = ""


@dataclass(frozen=True)
class Text:
    """文字列。name の場合は、空と改行などを認めない。"""

    default: Any
    label: str
    name: bool = False
    optional: bool = False


@dataclass(frozen=True)
class Flag:
    default: bool
    label: str


@dataclass(frozen=True)
class Choice:
    values: tuple[str, ...]
    default: str
    label: str


@dataclass(frozen=True)
class Identifier:
    """音色またはトラックの ID。"""

    label: str
    default: Any = REQUIRED


@dataclass(frozen=True)
class Rows:
    """決まった項目を持つオブジェクトの並び。key の項目の順に並べ、重複を認めない。"""

    fields: Mapping[str, "Field"]
    key: str
    maximum: int
    default: tuple[dict[str, Any], ...]
    label: str
    from_start: bool = False


@dataclass(frozen=True)
class Curve:
    """[tick, 値, つなぎ方] の並び。

    neutral は点がないときの値とする。None なら、音色の値を使う。
    """

    value: Number
    label: str
    neutral: float | None
    default: tuple[()] = ()


@dataclass(frozen=True)
class Group:
    """まとめて指定できる項目の組。書かなかった項目は、それぞれの初期値にする。"""

    fields: Mapping[str, "Field"]
    label: str
    default: tuple[()] = ()


type Field = Number | Text | Flag | Choice | Identifier | Rows | Curve | Group


def position(label: str, default: Any = REQUIRED, optional: bool = False) -> Number:
    return Number(0, MAXIMUM_TICK, default, label, integer=True, optional=optional, kind="position")


def _pitch(label: str, default: Any = REQUIRED, optional: bool = False) -> Number:
    return Number(
        LOWEST_NOTE, HIGHEST_NOTE, default, label, integer=True, optional=optional, kind="pitch"
    )


UNITS = (1, 2, 4, 8, 16, 32)
JOINS = ("linear", "step")

TEMPO_FIELDS: dict[str, Field] = {
    "start": position("変更する位置"),
    "bpm": Number(20, 400, REQUIRED, "四分音符を基準とするテンポ", digits=3),
}
METER_FIELDS: dict[str, Field] = {
    "start": position("変更する位置。小節の先頭に限る"),
    "beats": Number(1, 32, REQUIRED, "拍子の分子", integer=True),
    "unit": Number(1, 32, REQUIRED, "拍子の分母。1、2、4、8、16、32", integer=True),
}
KEY_FIELDS: dict[str, Field] = {
    "key": _pitch("割り当てる鍵"),
    "tone": Identifier("音色 ID"),
    "pitch": _pitch("鳴らす音高", 69),
    "volume": Number(0, 1, 1, "鍵の音量"),
}
NOTE_FIELDS: dict[str, Field] = {
    "start": position("開始位置"),
    "length": Number(1, MAXIMUM_TICK, REQUIRED, "長さ（tick）", integer=True),
    "pitch": _pitch("音高。ドラムトラックでは鍵"),
    "velocity": Number(1, 127, 100, "強さ", integer=True),
}
# 通常のトラックの音符だけの項目。数が多くなるため、初期値なら音符に書かない
PHRASE_FIELDS: dict[str, Field] = {
    "glide": Number(0, MAXIMUM_TICK, 0, "前の音の高さから滑る時間（tick）。0 は滑らない", integer=True),
    "glide_from": _pitch("滑り始める高さ。null は前の音符の高さ", None, optional=True),
    "legato": Flag(False, "前の音を鳴らし直さずにつなぐ。mono だけで使える"),
}


def note_fields(kind: str) -> dict[str, Field]:
    """トラックの種類に応じた、音符の項目を返す。"""
    return NOTE_FIELDS if kind == "drum" else {**NOTE_FIELDS, **PHRASE_FIELDS}


# 効果の名前。同じ名前のトラックの項目に、送る量を書く
EFFECTS = ("echo", "reverb", "chorus")
_HEAD: dict[str, Field] = {
    "id": Identifier("トラックの ID"),
    # 省略時は ID と同じにする
    "name": Text(None, "表示名。省略すると ID と同じ", name=True),
    "memo": Text("", "自由な書き込み"),
    "type": Choice(("tone", "drum"), "tone", "tone は通常、drum はドラム"),
}
_MODE: dict[str, Field] = {"mode": Choice(("poly", "mono"), "poly", "poly は和音、mono は単音")}
_MIX: dict[str, Field] = {
    "volume": Number(0, 1, 1, "トラックの音量"),
    "pan": Number(-1, 1, 0, "左右の定位。-1 が左、1 が右"),
    "echo": Number(0, 1, 0, "エコーへ送る量"),
    "reverb": Number(0, 1, 0, "リバーブへ送る量"),
    "chorus": Number(0, 1, 0, "コーラスへ送る量"),
}
_MIX_CURVES: dict[str, Field] = {
    "volume_curve": Curve(Number(0, 1, REQUIRED, "音量"), "音量の変化曲線", 1),
    "pan_curve": Curve(Number(-1, 1, REQUIRED, "pan に足す値"), "定位の変化曲線", 0),
}
# 音色の曲線と、合成エンジンで置き換える項目
TIMBRES = {
    "duty_curve": "duty",
    "noise_rate_curve": "noise_rate",
    "modulation_curve": "modulation",
    "feedback_curve": "feedback",
    "brightness_curve": "brightness",
}


def _timbre(source: str, name: str, label: str) -> Curve:
    """範囲を、合成エンジンの定義から作る。"""
    field = SOURCES[source][TIMBRES[name]]
    assert isinstance(field, EngineNumber)
    return Curve(Number(field.minimum, field.maximum, REQUIRED, label), f"{label}の変化曲線", None)


_VIBRATO: dict[str, Field] = {
    "vibrato_rate": Number(0.1, 20, 5.5, "ビブラートの速さ（Hz）"),
    "vibrato_delay": Number(0, 10, 0, "音の始まりから、揺れ始めるまでの時間（秒）"),
}
_TONE_CURVES: dict[str, Field] = {
    "vibrato_curve": Curve(
        Number(0, 2, REQUIRED, "揺れの深さ（半音）"), "ビブラートの深さの変化曲線", 0
    ),
    "duty_curve": _timbre("psg", "duty_curve", "矩形波の幅（%）。音源 psg"),
    "noise_rate_curve": _timbre("psg", "noise_rate_curve", "ノイズの細かさ（Hz）。音源 psg"),
    "modulation_curve": _timbre("opn", "modulation_curve", "変調の深さ。音源 opl2、opl3、opn、dx7"),
    "feedback_curve": _timbre(
        "opn", "feedback_curve", "フィードバックの強さ。音源 opl2、opl3、opn、dx7"
    ),
    "brightness_curve": _timbre("additive", "brightness_curve", "明るさ。音源 additive"),
}
# 保存する順に並べる。音符は別に扱う
TRACK_FIELDS: dict[str, dict[str, Field]] = {
    "tone": {
        **_HEAD,
        "tone": Identifier("音色 ID"),
        **_MODE,
        "midi_program": Number(1, 128, 81, "MIDI 出力で使う音色番号", integer=True),
        **_MIX,
        **_VIBRATO,
        "pitch_curve": Curve(Number(-12, 12, REQUIRED, "半音"), "音程の変化曲線", 0),
        **_MIX_CURVES,
        **_TONE_CURVES,
    },
    "drum": {
        **_HEAD,
        "keys": Rows(KEY_FIELDS, "key", 96, (), "鍵の割り当て"),
        **_MODE,
        **_MIX,
        **_MIX_CURVES,
    },
}

# 登録した音色の表示名。付けていない場合は、曲に書かない
TONE_NAME = Text(None, "音色の表示名。null は、音色 JSON の name", name=True, optional=True)

# ツールが管理する楽曲の項目
MANAGED_FIELDS: dict[str, Field] = {
    "revision": Number(1, _MAXIMUM_COUNTER, REQUIRED, "更新番号", integer=True),
    "engine_version": Text(None, "最後に保存した合成エンジンの版", name=True, optional=True),
    "next_note": Number(1, _MAXIMUM_COUNTER, REQUIRED, "次に付ける音符の番号", integer=True),
}
# 編集できる楽曲の項目
SONG_FIELDS: dict[str, Field] = {
    "name": Text(REQUIRED, "曲名", name=True),
    "memo": Text("", "自由な書き込み"),
    "volume": Number(0, 1, 0.5, "全体音量"),
    "length": Number(
        1,
        MAXIMUM_TICK,
        None,
        "曲末の位置。null は、最後の音符が終わる小節の末尾",
        integer=True,
        optional=True,
        kind="position",
    ),
    "maximum_minutes": Number(
        1, MAXIMUM_MINUTES, MAXIMUM_MINUTES, "曲の長さの上限（分）。曲末がこれを超える変更は断る", integer=True
    ),
    "loop_start": position("ループ開始点。null はループなし", None, optional=True),
    "tempos": Rows(
        TEMPO_FIELDS,
        "start",
        MAXIMUM_CHANGES,
        ({"start": 0, "bpm": 120},),
        "テンポの変更点",
        from_start=True,
    ),
    "meters": Rows(
        METER_FIELDS,
        "start",
        MAXIMUM_CHANGES,
        ({"start": 0, "beats": 4, "unit": 4},),
        "拍子の変更点",
        from_start=True,
    ),
}
SONG_FIELDS |= {
    "echo_settings": Group(
        {
            "time": Number(1, 3840, 360, "繰り返しの間隔（tick）", integer=True),
            "feedback": Number(0, 0.95, 0.6, "繰り返すごとに掛ける音量の値"),
            "repeats": Number(1, 16, 4, "繰り返しの回数", integer=True),
        },
        "エコーの設定",
    ),
    "reverb_settings": Group(
        {
            "time": Number(0.1, 5, 1.5, "響きの長さ（秒）"),
            "brightness": Number(0, 1, 0.5, "響きの明るさ。小さいほど高い音が早く消える"),
        },
        "リバーブの設定",
    ),
    "chorus_settings": Group(
        {
            "rate": Number(0.1, 5, 0.8, "揺れの速さ（Hz）"),
            "depth": Number(0, 10, 3, "揺れの幅（ミリ秒）"),
        },
        "コーラスの設定",
    ),
}
# エコーの間隔と回数を掛けた長さの上限（秒）
MAXIMUM_ECHO_SECONDS = 10
SONG_NAMES = ("format", "version", *MANAGED_FIELDS, *SONG_FIELDS, "tones", "tracks")
