"""コマンドの結果と終了コード。"""

import sys
from enum import IntEnum
from typing import Any

from retro_music_master.issues import (
    ContentError,
    FileError,
    Issue,
    IssueError,
    LibraryError,
    RevisionError,
    WorkError,
)
from retro_music_master.json_text import format_json


# 同じ原因の誤りが大量に並ばないよう、1回に返す数を絞る
_MAXIMUM_ERRORS = 50


class ExitCode(IntEnum):
    SUCCESS = 0
    INVALID_CONTENT = 1
    INVALID_ARGUMENT = 2
    FILE_ERROR = 3
    LIBRARY_UNAVAILABLE = 4
    INTERNAL_ERROR = 5
    REVISION_CONFLICT = 6
    WORK_STATE = 7


class ArgumentError(IssueError):
    """コマンドの引数の誤り。"""

    def __init__(self, message: str) -> None:
        super().__init__([Issue("invalid_argument", message)])


_EXIT_CODES: dict[type[IssueError], ExitCode] = {
    ContentError: ExitCode.INVALID_CONTENT,
    ArgumentError: ExitCode.INVALID_ARGUMENT,
    FileError: ExitCode.FILE_ERROR,
    LibraryError: ExitCode.LIBRARY_UNAVAILABLE,
    RevisionError: ExitCode.REVISION_CONFLICT,
    WorkError: ExitCode.WORK_STATE,
}


def exit_code(error: IssueError) -> ExitCode:
    return _EXIT_CODES[type(error)]


def write_success(result: dict[str, Any], warnings: list[Issue] | None = None) -> None:
    _write(
        {
            "ok": True,
            "result": result,
            "warnings": [warning.to_dict() for warning in warnings or []],
        }
    )


def write_failure(issues: list[Issue]) -> None:
    document = {"ok": False, "errors": [issue.to_dict() for issue in issues[:_MAXIMUM_ERRORS]]}
    if len(issues) > _MAXIMUM_ERRORS:
        document["omitted_errors"] = len(issues) - _MAXIMUM_ERRORS
    _write(document)


def _write(document: dict[str, Any]) -> None:
    # 端末の文字コードや改行変換に影響されないよう、バイト列で書く
    sys.stdout.buffer.write(format_json(document).encode("utf-8"))
    sys.stdout.buffer.flush()
