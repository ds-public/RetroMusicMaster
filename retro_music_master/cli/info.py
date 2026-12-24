"""AI が最初に読む、使い方の説明。値の範囲と操作は、検証に使う定義から作る。"""

from collections.abc import Mapping
from typing import Any

from retro_music_master.issues import Issue
from retro_music_master.song import fields
from retro_music_master.song.fields import (
    PHRASE_FIELDS,
    REQUIRED,
    SONG_FIELDS,
    TRACK_FIELDS,
    Choice,
    Curve,
    Field,
    Flag,
    Group,
    Number,
    Rows,
    Text,
    note_fields,
)
from retro_music_master.song.operations import OPERATIONS
from retro_music_master.song.patterns import SOURCES, load_patterns
from retro_music_master.song.pitch import HIGHEST_NOTE, LOWEST_NOTE, note_name
from retro_music_master.song.presets import PRESET_GROUPS, PRESET_INDEX
from retro_music_master.song.timing import QUARTER
from retro_music_master.synthesis.analysis import CLASH_LENGTH, MAXIMUM_BARS


TOPICS = {
    "song": "曲、トラック、音符の項目と、位置や音高の書き方",
    "operations": "edit で使う操作の一覧と、場所の書き方",
    "analysis": "analyze の値の読み方と、音量の目安",
    "patterns": "add-pattern で加えられる、ジャンルごとのリズムの定番パターン",
    "example": "そのまま使える操作ファイルの例",
}

# 音符の長さの目安（tick）
_LENGTHS = {
    "全音符": 1920,
    "二分音符": 960,
    "付点四分音符": 720,
    "四分音符": 480,
    "八分音符": 240,
    "八分音符の三連符": 160,
    "十六分音符": 120,
}


def describe(topic: str | None, warnings: list[Issue]) -> dict[str, Any]:
    """topic の説明を返す。省略すると全体の説明を返す。使えないファイルは warnings に加える。"""
    if topic is None:
        return _overview()
    if topic == "patterns":
        return {"topic": topic, "label": TOPICS[topic], **_patterns(warnings)}
    details = {
        "song": _song,
        "operations": _operations,
        "analysis": _analysis,
        "example": _example,
    }[topic]()
    return {"topic": topic, "label": TOPICS[topic], **details}


def _overview() -> dict[str, Any]:
    return {
        "purpose": "レトロ風ゲームの曲を、コマンドで作り、WAV、Ogg、MIDI に書き出す。",
        "workflow": [
            "rmm info song、rmm info operations、rmm info example で書き方を調べる",
            "rmm work begin 作業の内容 で、作業が終わるまで画面の操作を止める。終えたときと中断するときは、"
            "rmm work end で必ず戻す。5 分間コマンドを実行しないと自動で戻る",
            "rmm create フォルダ/名前.rmm.json --name 曲名 で空の曲を作る（1曲1フォルダ）",
            "rmm import-tone 曲 --revision 番号 --input lead.rtone.json --input bass.rtone.json で"
            "音色をまとめて登録する。音色 ID はファイル名（lead、bass）になる。変える場合は --id を同じ順に並べる",
            "操作の JSON をファイルに書き、rmm edit 曲 --revision 番号 --operations 操作.json で"
            "トラックと音符を加える",
            "リズムは、rmm add-pattern で定番パターンから加えてもよい（一覧は rmm info patterns）",
            "rmm analyze 曲 で、和音、音域、音量を小節ごとに確かめる（読み方は rmm info analysis）",
            "rmm edit 曲 --revision 番号 --set melody.volume=0.8 などで直し、もう一度分析する",
            "rmm render 曲 --output 名前.wav で書き出す（.ogg も選べる）。演奏情報だけを渡す場合は、"
            "rmm export-midi 曲 --output 名前.mid を使う",
        ],
        "topics": TOPICS,
        "render": {
            "loop": "ループする曲には、ループ情報を埋め込む（WAV は smpl チャンク、Ogg は LOOPSTART と LOOPLENGTH のコメント）。継ぎ目で余韻が"
            "途切れないよう、ループ点は曲の位置より余韻の分だけ後ろにずらし、末尾にも少し余分を"
            "付ける。そのため、結果の duration と loop は曲の長さと一致しなくてよい",
            "preview": "--loops 2 は、ループを2回演奏した後、続きを --fade の秒数だけ流しながら"
            "小さくする。ループ情報は付けない",
        },
        "others": {
            "gui": "人間に確認してもらう場合は、rmm gui 曲 で画面を開く。開いている間に edit した内容は、"
            "画面に自動で反映される",
            "copy": "別案を作る場合は、rmm copy 曲 --output 別のフォルダ/名前.rmm.json で複製する",
            "clean": "音色を差し替えた後に残る、使わなくなった音色ファイルを削除する",
            "check": "人間などが直接書き換えた曲に、誤りがないかを調べる",
        },
        "revision": "edit、import-tone、clean には、直前の結果の revision を渡す。番号が違う場合は、"
        "人間などが曲を変えているため、rmm show で読み直してから編集し直す。",
        "tones": {
            "source": "音色は RetroSoundMaster の rsm export-tone が書き出す .rtone.json を使う。"
            "このツールでは音色を作らない。",
            "level_db": "音色ごとに元の音量が違う。import-tone の結果の level_db（C4 を最大の強さで"
            "鳴らした音量）を比べ、小さい音色のトラックは volume を上げる。",
            "name": "画面に示す名前。音色 JSON の name を使い、edit の set_tone_name で曲ごとに変えられる。"
            "memo は音色 JSON の説明。割り当てには、いつも音色 ID を使う",
            "presets": {
                "index": str(PRESET_INDEX),
                "groups": PRESET_GROUPS,
                "usage": "索引は 1 行に 1 音色。tags や description で探し、索引からの相対パス file を "
                "import-tone の --input に渡す。音色 ID は、ファイル名の先頭の番号を除いたものになる。",
            }
            if PRESET_INDEX.is_file()
            else None,
        },
        "options": "各コマンドの指定は rmm <コマンド> --help で確かめられる。",
        "git_bash": "Git Bash では、rmm.bat のパスと引数の両方に空白があると起動できない。"
        "その場合は、空白のない相対パス（../rmm.bat など）で rmm.bat を呼ぶ。"
        "PowerShell では、そのまま使える。",
        "encoding": "結果は UTF-8 の JSON。スクリプトで読む場合は、文字コードに UTF-8 を指定する。",
        "errors": "失敗すると何も保存せず、errors に場所（path）、値、許容範囲（allowed）、"
        "操作の番号（operation）を返す。",
    }


def _patterns(warnings: list[Issue]) -> dict[str, Any]:
    sources = {}
    for name, source in SOURCES.items():
        patterns, issues = load_patterns(name)
        warnings += issues
        sources[name] = {
            "label": source.label,
            "description": source.description,
            "patterns": [
                {
                    "id": pattern.id,
                    "genre": pattern.genre,
                    "label": pattern.label,
                    "description": pattern.description,
                    "meter": f"{pattern.meter[0]}/{pattern.meter[1]}",
                    "bars": pattern.bars,
                    "tempo": list(pattern.tempo),
                }
                for pattern in patterns
            ],
        }
    return {
        "usage": "rmm add-pattern 曲 --revision 番号 --source FM --pattern pop_8beat --bar 1 --bars 8 で、"
        "音色の登録、トラックの追加、音符の追加をまとめて行う。加えた後は普通の音符として直せる。"
        "tempo は目安で、曲のテンポは変えない。meter は、範囲の拍子と同じものを選ぶ。",
        "sources": sources,
    }


def _song() -> dict[str, Any]:
    return {
        "song": _fields(SONG_FIELDS),
        "track": {
            kind: {
                **_fields(definitions),
                "type": _track_type(kind),
                "notes": {"label": "音符の配列。add_track で一緒に書ける", "fields": "note を参照"},
            }
            for kind, definitions in TRACK_FIELDS.items()
        },
        "note": {
            name: {**item, "only": "type が tone のトラック"} if name in PHRASE_FIELDS else item
            for name, item in _fields(note_fields("tone")).items()
        },
        "position": {
            "tick": f"四分音符を {QUARTER} とする整数。曲頭は 0",
            "bar": "「小節:拍」か「小節:拍:tick」の文字列。小節と拍は 1 から、tick は 0 から数える。"
            "1拍は拍子の分母の音符。例: \"3:1\" は3小節目の先頭、\"1:2:240\" は1小節目の2拍目の裏"
            "（4/4 の場合）",
            "lengths": _LENGTHS,
        },
        "pitch": f"ノート番号か音名。C4 が 60、A4 が 69。"
        f"{note_name(LOWEST_NOTE)}（{LOWEST_NOTE}）〜{note_name(HIGHEST_NOTE)}（{HIGHEST_NOTE}）。"
        "半音は C#4、Bb3 のように書く",
        "rules": [
            "同じトラックで、同じ高さの音符は時間を重ねられない。mono では、違う高さでも重ねられない",
            "前の音符が終わる位置から、次の音符を始めてよい",
            "音符は曲末（length）を超えられない。length が null なら、最後の音符が終わる小節の末尾が曲末",
            "ループする曲は loop_start を指定する。曲末まで演奏すると loop_start に戻る。"
            "曲末の余韻は、戻った後の音に重なる",
            "ドラムトラックでは、keys で鍵に音色を割り当て、音符の pitch で鍵を選ぶ",
            "音量は、velocity / 127、トラックの volume、音量の曲線、全体の volume を掛け、"
            "その2乗を振幅にする。0.7 で約半分（−6 dB）になる",
            "変化曲線は [位置, 値, つなぎ方] の配列。つなぎ方は linear（次の点まで直線）か "
            "step（次の点まで同じ値）で、省略すると linear。値を急に変えるには、前の点を step にする",
            "変化曲線の最初の点より前は最初の値、最後の点より後は最後の値になる。途中から変える場合は、"
            "edit_curve を使う",
            "ループの継ぎ目は自動で整える。戻った後に始まる音は戻った位置の値、曲末をまたぐ余韻は"
            "曲末の値になる。対策の指定は要らない",
            "音色の曲線（duty_curve、noise_rate_curve、modulation_curve、feedback_curve、"
            "brightness_curve）は、音色の値を曲線の値に置き換え、鳴っている間に音色を変える。使える"
            "曲線は音源で決まり、合わなければ警告して無視する。点がなければ音色の値のまま。使える"
            "曲線と音色の値は、import-tone と rmm show の tones の timbre で分かる。この値を基準に増減する",
            "duty_curve は音量も変える。50 に比べ、25 で約 5 dB、12.5 で約 8 dB 小さい。太さだけを"
            "変えたい場合は、volume_curve で補う",
            "pan_curve は pan に足し、-1〜1 に収める。音を左右に動かす",
            "vibrato_curve は揺れの深さで、音符ごとに揺れ始める。長い音だけ後から揺らすには "
            "vibrato_delay を 0.3 秒前後にする。0.2〜0.4 半音が自然な深さ",
            "glide（tick）を付けた音符は、前の音の高さから滑って始まる。mono では前の音符から自動で決まり、"
            "poly では glide_from に音高を書く。30〜120 程度が自然。長いほど滑りが目立つ",
            "legato を true にした音符は、前の音符の終わりから始まる場合に、鳴らし直さずにつながる。"
            "mono だけで使える。glide と合わせると、音程が滑らかに変わる",
            "ループで戻ったときの最初の音符は、曲末の最後の音から滑り、レガートは切って鳴らし直す",
            "echo、reverb、chorus は、その効果へ送る量。0.3〜0.5 で控えめ、0.7 以上で強く掛かる。送る量の2乗が"
            "振幅になる。設定は曲に1組で、echo_settings などに書く",
            "エコーは、主旋律や分散和音に掛けると奥行きが出る。time は tick で、付点八分の 360 や八分の 240 が"
            "リズムに合う。低音と打楽器に強く掛けると濁る",
            "リバーブは、和音や鐘に掛けると空間が広がる。コーラスは、持続する和音や弦を厚くする",
            "効果の響きもループの継ぎ目で途切れない。響きが長いほど、書き出すファイルは長くなる",
            "1か所だけのビブラートと滑り上がりは、add_vibrato と add_slide でも作れる",
            "音高のない音色（ノイズなど。pitch_mode が unpitched）は、pitch を変えても音が変わらない",
        ],
        "limits": {
            "seconds": fields.MAXIMUM_SECONDS,
            "tracks": fields.MAXIMUM_TRACKS,
            "notes": fields.MAXIMUM_NOTES,
            "note_seconds": fields.MAXIMUM_NOTE_SECONDS,
            "tones": fields.MAXIMUM_TONES,
        },
    }


def _track_type(kind: str) -> dict[str, Any]:
    result: dict[str, Any] = {"label": "トラックの種類", "values": [kind]}
    if kind == "tone":
        return {**result, "default": kind}
    return {**result, "required": True}


def _operations() -> dict[str, Any]:
    return {
        "file": '{ "operations": [ { "op": "操作名", ... }, ... ] } を --operations に渡す。'
        "並び順に適用し、最後の状態を検証する。1つでも誤りがあれば何も変えない",
        "paths": {
            "song": "項目名だけを書く。例: volume、length、loop_start、tempos、meters。"
            "効果の設定は1項目ずつでもよい。例: reverb_settings.time",
            "track": "トラック ID と項目名。例: melody.volume、melody.pitch_curve",
            "note": "音符 ID と項目名。例: n2.pitch",
        },
        "set_option": "edit --set 場所=値 でも変えられる。配列も指定できるが、引用符が"
        "取り除かれる端末があるため、操作ファイルを勧める",
        "operations": {
            name: {
                "description": operation.description,
                "required": operation.required,
                "optional": operation.optional,
            }
            for name, operation in OPERATIONS.items()
        },
        "note": "位置の項目（start、from、to、at など）には小節:拍、pitch と key には音名も使える。"
        "位置は、その操作の時点の拍子で数えるため、拍子は先に設定する",
    }


def _analysis() -> dict[str, Any]:
    return {
        "whole": {
            "duration": "余韻を除く長さ（秒）",
            "peak_db": "最大振幅。0 を超えると音割れする。ループで戻った後の余韻の重なりも含む",
            "clipping": "音割れの有無",
            "safe_volume": "音割れする場合に、収まる全体音量（volume）",
            "clashes": f"半音違いの音符が {CLASH_LENGTH} tick 以上重なる場所。"
            "オクターブを隔てた音は含まない。意図した響きなら直さなくてよい",
            "loop": "継ぎ目で余韻が途切れないよう、書き出しのループ位置を後ろへずらす長さ（秒）と、その"
            "原因。tail は曲末の余韻、crossing は開始点をまたぐ音、glide は開始点の最初の音符の滑り"
            "（glide_from を書くと短くなる）。effect は、響きを足した効果。ファイルが長くなるだけで、"
            "ループの長さは変わらない",
            "loop_gaps": "曲末と戻った位置とで値が違う変化曲線。雑音にはならないが、音量、定位、"
            "音色が変わって聞こえる。意図しない場合は、両端の値を揃える",
            "next_from": f"1回に返すのは {MAXIMUM_BARS} 小節まで。続きは --from にこの値を渡す",
        },
        "bars": {
            "beats": "各拍の先頭で鳴っている音名（ドラムを除く）。空の配列は、その拍に音がないことを示す",
            "level_db": "平均の音量（実効値）。tracks の中ではトラックごとの音量。null は無音。"
            "1周目の音量で、前の周の余韻は含まない",
            "tracks": "小節内で始まる音符の数、最低音、最高音、音量。"
            "音符も余韻もないトラックは省く",
        },
        "guidelines": [
            "peak_db は −6〜−1 程度を目安にし、全体の volume で調整する",
            "主旋律の level_db は、和音や分散和音より 6〜12 dB 大きくすると聞き取りやすい",
            "低音は主旋律と同じくらいにする。打楽器は短いため、level_db は実際の印象より小さく出る",
            "volume を x 倍にすると、音量は 40 × log10(x) dB 変わる。0.84 倍で −3 dB、0.71 倍で −6 dB",
            "ループする曲では、最後の小節の beats から、ループ開始点の小節の beats へ自然に戻るかを確かめる",
        ],
        "options": "--track、--from、--to で絞れる。--score-only では音量を調べず、すぐに返す",
    }


def _example() -> dict[str, Any]:
    chords = (["C4", "E4", "G4"], ["B3", "D4", "G4"])
    return {
        "description": "2小節を2回繰り返す、4小節のループ曲",
        "commands": [
            "rmm create demo/demo.rmm.json --name 例",
            "rmm import-tone demo/demo.rmm.json --revision 1 --input lead.rtone.json"
            " --input pad.rtone.json --input kick.rtone.json",
            "rmm edit demo/demo.rmm.json --revision 2 --operations demo.json",
            "rmm analyze demo/demo.rmm.json",
            "rmm render demo/demo.rmm.json --output demo.wav",
        ],
        "operations_file": {
            "operations": [
                {"op": "set", "path": "tempos", "value": [{"start": 0, "bpm": 130}]},
                {"op": "set", "path": "length", "value": "5:1"},
                {"op": "set", "path": "loop_start", "value": "1:1"},
                {
                    "op": "add_track",
                    "track": {
                        "id": "melody",
                        "name": "主旋律",
                        "tone": "lead",
                        "mode": "mono",
                        "notes": [
                            {"start": "1:1", "length": 480, "pitch": "E5"},
                            {"start": "1:2", "length": 240, "pitch": "G5", "velocity": 110},
                            {"start": "1:2:240", "length": 720, "pitch": "C6"},
                            {"start": "2:1", "length": 960, "pitch": "B5"},
                            {"start": "2:3", "length": 960, "pitch": "D5"},
                        ],
                    },
                },
                {
                    "op": "add_track",
                    "track": {
                        "id": "chords",
                        "name": "和音",
                        "tone": "pad",
                        "volume": 0.6,
                        "volume_curve": [["1:1", 1, "linear"], ["2:4", 0.8, "step"], ["3:1", 1]],
                        "notes": [
                            {"start": f"{bar}:1", "length": 1920, "pitch": pitch}
                            for bar, chord in enumerate(chords, 1)
                            for pitch in chord
                        ],
                    },
                },
                {
                    "op": "add_track",
                    "track": {
                        "id": "drums",
                        "name": "ドラム",
                        "type": "drum",
                        "keys": [{"key": "C2", "tone": "kick", "pitch": "A1"}],
                        "notes": [
                            {"start": f"1:{beat}", "length": 120, "pitch": "C2"}
                            for beat in (1, 3)
                        ],
                    },
                },
                {
                    "op": "copy_notes",
                    "track": "drums",
                    "from": "1:1",
                    "to": "2:1",
                    "at": "2:1",
                    "times": 3,
                },
                *(
                    {"op": "copy_notes", "track": name, "from": "1:1", "to": "3:1", "at": "3:1"}
                    for name in ("melody", "chords")
                ),
                {"op": "add_vibrato", "track": "melody", "from": "4:3:240", "to": "5:1"},
            ]
        },
    }


def _fields(definitions: Mapping[str, Field]) -> dict[str, Any]:
    return {name: _field(definition) for name, definition in definitions.items()}


def _field(field: Field) -> dict[str, Any]:
    result: dict[str, Any] = {"label": field.label}
    if isinstance(field, Number):
        kind = {"position": "position", "pitch": "pitch"}.get(field.kind)
        result["type"] = kind or ("integer" if field.integer else "number")
        result |= {"min": field.minimum, "max": field.maximum}
    elif isinstance(field, Group):
        # 初期値は、項目ごとに示す
        return {**result, "type": "object", "fields": _fields(field.fields)}
    elif isinstance(field, Flag):
        result["type"] = "boolean"
    elif isinstance(field, Text):
        result["type"] = "string"
    elif isinstance(field, Choice):
        result["values"] = list(field.values)
    elif isinstance(field, Rows):
        result |= {"type": "array", "item": _fields(field.fields)}
    elif isinstance(field, Curve):
        value = {"min": field.value.minimum, "max": field.value.maximum}
        result |= {"type": "curve", "value": {"label": field.value.label, **value}}
    else:
        result["type"] = "id"
    if field.default is REQUIRED:
        result["required"] = True
    elif isinstance(field, Rows | Curve):
        result["default"] = [dict(row) for row in field.default]
    else:
        result["default"] = field.default
    return result
