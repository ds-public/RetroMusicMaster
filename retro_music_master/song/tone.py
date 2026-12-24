"""音色 JSON の検証。形式は RetroSoundMaster の documents/08-ToneFormat.md に示す。"""

import hashlib
import re
from pathlib import Path
from typing import Any

from retro_synth.fields import FM_SOURCES, SOURCES, check_tone
from retro_synth.sample import decode_sample

from retro_music_master.issues import ContentError, Issue
from retro_music_master.json_text import parse

TONE_EXTENSION = ".rtone.json"
# プリセット音色のファイル名に付く、並び順の番号
_TONE_NUMBER = re.compile(r"^[0-9]+_(?=[a-z])")
_NAMES = ("format", "version", "name", "reference", "pitch_mode", "tone")
# 版 1 には memo がない
_FIELDS = {1: {*_NAMES}, 2: {*_NAMES, "memo"}}
_TONE_NAME = re.compile(r"[^\x00-\x1f\x7f]+")


def tone_name(source: Path) -> str:
    """音色のファイル名から、拡張子と先頭の番号を除いた名前を返す。"""
    return _TONE_NUMBER.sub("", source.name.removesuffix(TONE_EXTENSION))


def normalize(content: bytes) -> bytes:
    """改行を LF に揃え、BOM を除く。ハッシュの計算と保存に使う。"""
    return content.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n")


def digest(content: bytes) -> str:
    return hashlib.sha256(normalize(content)).hexdigest()


def parse_tone(content: bytes) -> dict[str, Any]:
    """音色 JSON を読み、合成に使えることを確かめて返す。"""
    try:
        document = parse(content)
        _check(document)
    except ContentError as error:
        issue = error.issues[0]
        raise _invalid(issue.message, issue.details) from error
    except (ValueError, TypeError, KeyError, AttributeError, IndexError) as error:
        # エンジンの検証は、項目の型が大きく違う場合に ValueError 以外も送出する
        raise _invalid(f"音色の内容に誤りがあります: {error}") from error
    return document


def _check(document: Any) -> None:
    if not isinstance(document, dict) or document.get("format") != "retro_tone":
        raise ValueError("RetroSoundMaster が書き出した音色 JSON ではありません。")
    if type(document.get("version")) is not int or document["version"] not in _FIELDS:
        raise ValueError(f"対応していない音色の版です: {document.get('version')}")
    names = _FIELDS[document["version"]]
    if set(document) != names:
        raise ValueError(f"項目に過不足があります: {sorted(set(document) ^ names)}")
    if not isinstance(document["name"], str) or not _TONE_NAME.fullmatch(document["name"]):
        raise ValueError("音色の名前に使えない文字があります。")
    if not isinstance(document.get("memo", ""), str):
        raise ValueError("音色の説明（memo）は文字列にしてください。")
    if document["reference"] != {"note": "A4", "frequency": 440}:
        raise ValueError("音高の基準は A4 = 440 Hz だけに対応しています。")
    tone = document["tone"]
    if not isinstance(tone, dict) or tone.get("source") not in tuple(SOURCES):
        raise ValueError(f"音源は {'、'.join(SOURCES)} のどれかにしてください。")
    check_tone(tone)
    if tone["source"] == "pcm":
        decode_sample(tone["sample"]["data"], tone["sample"]["bits"])
    if document["pitch_mode"] not in _pitch_modes(tone):
        raise ValueError(f"音高の区分「{document['pitch_mode']}」が、音色の設定と合いません。")


def _pitch_modes(tone: dict[str, Any]) -> tuple[str, ...]:
    source = tone["source"]
    if source == "pcm":
        return ("pitched", "unknown") if tone["a4_speed"] == 1 else ("pitched",)
    unpitched = (source == "psg" and tone["square_volume"] == 0) or (
        source in FM_SOURCES and all("frequency" in item for item in tone["operators"])
    )
    return ("unpitched",) if unpitched else ("pitched",)


def _invalid(message: str, details: dict[str, Any] | None = None) -> ContentError:
    return ContentError([Issue("invalid_tone", message, details or {})])
