"""JSON の読み取りと整形。曲のファイルとコマンドの結果で共通に使う。"""

import json
from typing import Any, NoReturn

from retro_music_master.issues import ContentError, Issue

# 1行にまとめる長さの上限（文字数）
_LINE_WIDTH = 160


def parse(content: bytes) -> Any:
    """UTF-8 の JSON を読む。項目名の重複と、JSON にない数値は誤りとする。"""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise _invalid("UTF-8 として読めません。") from error
    try:
        return json.loads(text, object_pairs_hook=_unique, parse_constant=_reject_constant)
    except json.JSONDecodeError as error:
        details = {"line": error.lineno, "column": error.colno}
        raise _invalid(f"JSON として読めません: {error.msg}", details) from error
    except RecursionError as error:
        raise _invalid("JSON の入れ子が深すぎます。") from error
    except ValueError as error:
        raise _invalid(f"JSON として読めません: {error}") from error


def format_json(value: Any) -> str:
    """入れ子のない短い値は1行にまとめ、音符が多くても読みやすくする。"""
    return _format(value, "") + "\n"


def _format(value: Any, indent: str) -> str:
    items = value.values() if isinstance(value, dict) else value
    if not isinstance(value, dict | list) or not value:
        return _scalar(value)
    if not any(isinstance(item, dict | list) for item in items):
        line = _scalar(value)
        if len(line) <= _LINE_WIDTH:
            return line
    inner = indent + "\t"
    if isinstance(value, dict):
        rows = [f"{_scalar(name)}: {_format(item, inner)}" for name, item in value.items()]
        opening, closing = "{", "}"
    elif any(isinstance(item, dict | list) for item in value):
        rows = [_format(item, inner) for item in value]
        opening, closing = "[", "]"
    else:
        # 音符の ID などの長い並びは、1行に収まる数ずつ並べる
        rows = [""]
        for item in map(_scalar, value):
            if rows[-1] and len(rows[-1]) + len(item) + 2 > _LINE_WIDTH:
                rows.append(item)
            else:
                rows[-1] += f", {item}" if rows[-1] else item
        opening, closing = "[", "]"
    return f"{opening}\n" + ",\n".join(inner + row for row in rows) + f"\n{indent}{closing}"


def _scalar(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _invalid(message: str, details: dict[str, Any] | None = None) -> ContentError:
    return ContentError([Issue("invalid_json", message, details or {})])


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        names = [name for name, _ in pairs]
        repeated = next(name for name in names if names.count(name) > 1)
        raise _invalid(f"項目名「{repeated}」が重複しています。")
    return result


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} は使えません。")
