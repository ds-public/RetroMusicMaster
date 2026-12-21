"""ソフトウェアの名称や版などの情報。直下の SoftwareInfo.json で管理する。"""

import json
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INFORMATION_FILE = ROOT / "SoftwareInfo.json"


@dataclass(frozen=True)
class Software:
    name: str
    author: str
    version: str
    copyright: str
    license: str
    # 表示名と、ライセンス文のファイル
    license_files: tuple[tuple[str, Path], ...]
    manual: Path
    release_note: Path


def load_software(path: Path = INFORMATION_FILE) -> Software:
    """情報を読む。読めない場合と、項目が欠けている場合は ValueError とする。"""
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
        texts = [
            document[key] for key in ("name", "author", "version", "copyright", "license")
        ]
        files = [(item["label"], item["file"]) for item in document["license_files"]]
        pages = [document["manual"], document["release_note"]]
        if not all(isinstance(value, str) for value in [*texts, *pages, *sum(files, ())]):
            raise TypeError("文字列ではない項目があります")
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(f"{path.name} を読み込めません: {error}") from error
    folder = path.parent
    return Software(
        *texts,
        tuple((label, folder / file) for label, file in files),
        folder / pages[0],
        folder / pages[1],
    )


def read_version() -> str:
    """版だけを読む。情報のファイルが壊れていても、作業は続けられるようにする。"""
    try:
        return load_software().version
    except ValueError:
        return "不明"
