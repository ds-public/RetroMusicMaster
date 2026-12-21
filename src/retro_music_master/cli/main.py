"""コマンドの入口。"""

import argparse
import platform
import re
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn

import retro_synth

import retro_music_master
from retro_music_master import work
from retro_music_master.cli import commands
from retro_music_master.cli.info import TOPICS
from retro_music_master.cli.result import (
    ArgumentError,
    ExitCode,
    exit_code,
    write_failure,
    write_success,
)
from retro_music_master.issues import Issue, IssueError
from retro_music_master.output.audio import DEFAULT_FADE, DEFAULT_RATE, SAMPLE_RATES
from retro_music_master.output.ogg import DEFAULT_QUALITY, MAXIMUM_QUALITY
from retro_music_master.song.folder import SONG_EXTENSION
from retro_music_master.song.patterns import SOURCES


# 曲を変えるコマンド。実行すると、画面の操作を止める
_CHANGES = (commands.create, commands.import_tone_file, commands.edit, commands.add_pattern, commands.copy, commands.clean)
# argparse の英語の文を置き換える
_MESSAGES = (
    (r"^the following arguments are required: (.*)", r"\1 を指定してください"),
    (r"^unrecognized arguments: (.*)", r"使えない指定です: \1"),
    (r"^argument (.*?): ", r"\1: "),
    (r"expected one argument", "値を1つ指定してください"),
    (r"invalid choice: (.*) \(choose from (.*)\)", r"\1 は使えません。\2 から選んでください"),
    (r"invalid int value: (.*)", r"\1 は整数ではありません"),
    (r"invalid float value: (.*)", r"\1 は数値ではありません"),
)


class _Parser(argparse.ArgumentParser):
    """引数の誤りを、文章ではなく例外として伝える。"""

    def error(self, message: str) -> NoReturn:
        for pattern, text in _MESSAGES:
            message = re.sub(pattern, text, message)
        raise ArgumentError(f"引数に誤りがあります: {message}")


class _HelpRequested(Exception):
    """必須の引数がなくても使い方を返すため、解析を打ち切る。"""


class _HelpAction(argparse.Action):
    def __call__(self, parser: argparse.ArgumentParser, *_: object) -> NoReturn:
        raise _HelpRequested(parser.format_help())


def _create_parser() -> _Parser:
    parser = _Parser(prog="rmm", add_help=False, allow_abbrev=False)
    _add_help(parser)
    parser.add_argument("--version", action="store_true", help="版の情報を返す")
    subparsers = parser.add_subparsers(metavar="<コマンド>")

    def add(
        name: str, function: Callable[[argparse.Namespace], commands.Outcome], description: str
    ) -> argparse.ArgumentParser:
        command = subparsers.add_parser(
            name, help=description, description=description, add_help=False, allow_abbrev=False
        )
        if name not in ("info", "gui", "work"):
            command.add_argument("file", metavar="<曲>", help="名前.rmm.json")
        _add_help(command)
        command.set_defaults(function=function)
        return command

    info = add("info", commands.info, "使い方、項目、操作、記述例を返す。最初に実行する")
    info.add_argument(
        "topic", metavar="<対象>", nargs="?", choices=list(TOPICS), help="、".join(TOPICS)
    )

    create = add("create", commands.create, "空の曲を作る")
    create.add_argument("--name", metavar="<曲名>", help="省略すると、ファイル名を使う")
    _add_dry_run(create)

    show = add("show", commands.show, "曲の内容を返す")
    show.add_argument("--track", metavar="<ID>", help="1つのトラックの音符も返す")
    _add_range(show, "この範囲で始まる音符も返す")
    show.add_argument("--target", metavar="<場所>", help="例: volume、melody.volume、n2.pitch")

    tone = add("import-tone", commands.import_tone_file, "音色 JSON を登録、差し替える")
    _add_revision(tone)
    tone.add_argument(
        "--id",
        metavar="<音色 ID>",
        action="append",
        help="例: lead。--input と同じ順に並べる。すべて省くと、ファイル名を使う",
    )
    tone.add_argument(
        "--input",
        metavar="<JSON>",
        action="append",
        required=True,
        help="RetroSoundMaster が書き出した 名前.rtone.json。複数回指定できる",
    )
    tone.add_argument("--replace", action="store_true", help="登録済みの音色を差し替える")
    _add_dry_run(tone)

    edit = add("edit", commands.edit, "指定箇所を変更する")
    _add_revision(edit)
    edit.add_argument("--operations", metavar="<JSON>", help="操作のファイル。- は標準入力")
    edit.add_argument(
        "--set",
        metavar="<場所>=<値>",
        action="append",
        help="例: n2.pitch=F5。複数回指定できる。引用符を含む配列は --operations を使う",
    )
    _add_dry_run(edit)

    pattern = add("add-pattern", commands.add_pattern, "定番パターンを加える。一覧は rmm info patterns に示す")
    _add_revision(pattern)
    pattern.add_argument(
        "--source",
        choices=list(SOURCES),
        required=True,
        help="音源。" + "、".join(f"{name}（{item.label}）" for name, item in SOURCES.items()),
    )
    pattern.add_argument("--pattern", metavar="<パターン ID>", required=True, help="例: pop_8beat")
    pattern.add_argument("--bar", metavar="<小節>", type=int, required=True, help="開始の小節。1 から数える")
    pattern.add_argument("--bars", metavar="<小節数>", type=int, required=True, help="型を繰り返して埋める長さ")
    pattern.add_argument("--track", metavar="<ID>", help="加えるドラムのトラック。省略すると新しく作る")
    pattern.add_argument(
        "--replace", action="store_true", help="--track のトラックで、範囲にある音符を先に消す"
    )
    _add_dry_run(pattern)

    add("check", commands.check, "保存せずに妥当性を調べる")

    analyze = add("analyze", commands.analyze, "楽譜と音量の特徴を、小節ごとに返す")
    analyze.add_argument(
        "--track", metavar="<ID>", action="append", help="調べるトラック。複数回指定できる"
    )
    _add_range(analyze, "範囲の開始")
    analyze.add_argument("--score-only", action="store_true", help="音量を調べず、すぐに返す")

    render = add("render", commands.render, "WAV または Ogg を書き出す。ループする曲では、ループ情報も埋め込む")
    render.add_argument("--output", metavar="<音声ファイル>", required=True, help="名前.wav か 名前.ogg")
    render.add_argument(
        "--rate",
        type=int,
        choices=SAMPLE_RATES,
        default=DEFAULT_RATE,
        help=f"サンプルレート（Hz）。既定は {DEFAULT_RATE}",
    )
    render.add_argument(
        "--quality",
        metavar="<0〜10>",
        type=int,
        choices=range(MAXIMUM_QUALITY + 1),
        help=f"Ogg の品質。大きいほど高音質。既定は {DEFAULT_QUALITY}",
    )
    render.add_argument(
        "--loops", metavar="<回数>", type=int, help="鑑賞用に、ループを指定回数だけ演奏し、続きをフェードさせる"
    )
    render.add_argument(
        "--fade", metavar="<秒>", type=float, help=f"鑑賞用のフェードの長さ。演奏の後に加わる。既定は {DEFAULT_FADE}"
    )
    render.add_argument(
        "--track", metavar="<ID>", action="append", help="書き出すトラック。複数回指定できる"
    )
    render.add_argument("--force", action="store_true", help="既存のファイルを上書きする")
    _add_dry_run(render)

    midi = add("export-midi", commands.export_midi, "MIDI を書き出す。音色は含まれない")
    midi.add_argument("--output", metavar="<MIDI ファイル>", required=True, help="名前.mid")
    midi.add_argument(
        "--track", metavar="<ID>", action="append", help="書き出すトラック。複数回指定できる"
    )
    midi.add_argument("--force", action="store_true", help="既存のファイルを上書きする")
    _add_dry_run(midi)

    copy = add("copy", commands.copy, "参照中の音色ごと、別の曲フォルダへ複製する")
    copy.add_argument("--output", metavar="<曲>", required=True, help="複製先の 名前.rmm.json")
    _add_dry_run(copy)

    gui = add("gui", commands.gui, "人間が確認するための画面を起動する")
    gui.add_argument("file", metavar="<曲>", nargs="?", help="名前.rmm.json")

    clean = add("clean", commands.clean, "参照されていない音色ファイルを削除する")
    _add_revision(clean)
    _add_dry_run(clean)

    status = add("work", commands.work_status, "AI の作業中に、画面の操作を止める。終わったら end で戻す")
    status.add_argument(
        "action",
        metavar="<操作>",
        choices=("begin", "note", "end"),
        help="begin で始め、note で表示する内容を変え、end で終える",
    )
    status.add_argument("text", metavar="<内容>", nargs="?", help="画面に示す作業の内容。例: 町の曲を作成中")
    return parser


def _add_help(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-h", "--help", action=_HelpAction, nargs=0, help="使い方を返す")


def _add_dry_run(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dry-run", action="store_true", help="保存せずに結果だけを返す")


def _add_revision(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--revision", metavar="<番号>", type=int, required=True, help="最後に読んだ更新番号"
    )


def _add_range(parser: argparse.ArgumentParser, description: str) -> None:
    text = f"{description}。tick、小節:拍、小節:拍:tick で指定する。3小節目の先頭は 3:1（3 は 3 tick）"
    parser.add_argument("--from", metavar="<位置>", dest="start", help=text)
    parser.add_argument("--to", metavar="<位置>", dest="end", help="範囲の終了。この位置は含まない")


def _run(arguments: list[str]) -> None:
    parser = _create_parser()
    try:
        options = parser.parse_args(arguments)
    except _HelpRequested as request:
        write_success({"help": str(request)})
        return
    if options.version:
        write_success(
            {
                "version": retro_music_master.__version__,
                "engine_version": retro_synth.__version__,
                "python_version": platform.python_version(),
            }
        )
    elif hasattr(options, "function"):
        write_success(*_execute(options))
    else:
        parser.error("コマンドを指定してください。使い方は --help で確認できます。")


def _execute(options: argparse.Namespace) -> commands.Outcome:
    """コマンドを実行し、AI が作業していることを画面に伝える。"""
    if options.function is commands.work_status:
        return options.function(options)
    if options.function in _CHANGES and not options.dry_run:
        work.touch(f"{Path(options.file).name.removesuffix(SONG_EXTENSION)} を変更しています")
    else:
        work.refresh()
    try:
        return options.function(options)
    finally:
        # 時間のかかる書き出しの直後に、途絶えたと判断されないようにする
        work.refresh()


def main(arguments: list[str]) -> int:
    """コマンドを実行し、終了コードを返す。"""
    try:
        _run(arguments)
    except IssueError as error:
        write_failure(error.issues)
        return exit_code(error)
    except Exception as error:
        # 標準出力は JSON だけに保ち、原因の調査に使う情報は標準エラーに出す
        traceback.print_exc(file=sys.stderr)
        write_failure([Issue("internal_error", f"内部エラーが発生しました: {error}")])
        return ExitCode.INTERNAL_ERROR
    return ExitCode.SUCCESS
