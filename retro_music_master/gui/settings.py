"""利用者ごとの設定。曲には含めない。"""

import contextlib
import json
import os
import shutil
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from retro_music_master.issues import FileError
from retro_music_master.storage import save, try_lock, unlock
from retro_music_master.system_folder import redirected, system_folder

_MAXIMUM_RECENT = 10


@dataclass
class Settings:
    """画面の設定。値の型が違う項目は、初期値に戻して使う。"""

    # 枠とタイトルバーを除いた、窓の大きさ。表示倍率を掛けた後の、実際の画素で表す
    width: int = 1600
    height: int = 900
    # Qt が作る窓の位置と最大化の状態、区切りの位置を、文字列にしたもの
    window: str = ""
    columns: str = ""
    rows: str = ""
    left: str = ""
    loop: bool = True
    others: bool = True
    # 音色とドラムのトラックを、1 つずつ同時に編集するか
    dual: bool = False
    # 配色。light か dark とし、空なら Windows の設定に従う
    theme: str = ""
    snap: int = 120
    # マウスを重ねた部品の説明を表示するか
    tips: bool = True
    recent: list[str] = field(default_factory=list)
    # 編集した音符を短く鳴らすか
    sound: bool = True
    # 書き出し画面の前回の設定
    export_kind: str = "wav"
    export_preview: bool = False
    export_loops: int = 2
    export_fade: float = 5.0
    export_rate: int = 44100
    export_quality: int = 6
    export_folder: str = ""

    def opened(self, path: Path) -> None:
        """最近使った曲の先頭に加える。"""
        others = [item for item in self.recent if item != str(path)]
        self.recent = [str(path), *others][:_MAXIMUM_RECENT]


def settings_folder() -> Path:
    """設定と控えの置き場所。以前の保存先に残っていれば、先に移す。"""
    folder = system_folder()
    if not redirected():
        move_former(former_folder(), folder)
    return folder


def former_folder() -> Path:
    """以前の保存先。利用者のフォルダの中にある。"""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData/Local") / "RetroMusicMaster"
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "RetroMusicMaster"


def move_former(old: Path, new: Path) -> None:
    """設定と控えを移し、空になった以前のフォルダを消す。新しい側にあるものを優先する。"""
    recovery = old / "recovery"
    # 移せなければ残し、次の起動でやり直す
    with contextlib.suppress(OSError):
        if not old.is_dir():
            return
        settings = old / "settings.json"
        if settings.exists():
            if not (new / "settings.json").exists():
                new.mkdir(parents=True, exist_ok=True)
                shutil.copy2(settings, new / "settings.json")
            settings.unlink()
        if recovery.is_dir():
            for file in [path for path in recovery.iterdir() if path.suffix != ".lock"]:
                _move_backup(file, new / "recovery")
            for file in recovery.glob("*.lock"):
                with contextlib.suppress(OSError):
                    file.unlink()  # 使っている画面があれば消せない
            recovery.rmdir()
        old.rmdir()


def _move_backup(file: Path, folder: Path) -> None:
    """未保存の曲の控えを移す。別の画面が使っているものと、移す先に同じ名前があるものは残す。"""
    lock = file.with_name(file.name + ".lock")
    if (folder / file.name).exists():
        return
    if lock.exists():
        with open(lock, "r+b") as stream:
            if not try_lock(stream):
                return
            unlock(stream)
    folder.mkdir(parents=True, exist_ok=True)
    shutil.move(file, folder / file.name)


def load_settings() -> tuple[Settings, str | None]:
    """設定と、読めなかった場合の理由を返す。"""
    path = settings_folder() / "settings.json"
    result = Settings()
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(values, dict):
            raise ValueError("形式が正しくありません")
    except FileNotFoundError:
        return result, None
    except (OSError, ValueError, RecursionError) as error:
        return result, f"設定を読めないため、初期値で起動しました: {error}"
    damaged = False
    for item in fields(Settings):
        if item.name in values:
            value = values[item.name]
            default = getattr(result, item.name)
            if isinstance(default, float) and type(value) is int:
                value = float(value)
            valid = type(value) is type(default)
            if item.name == "recent" and valid:
                valid = all(isinstance(path, str) for path in value)
            if valid:
                setattr(result, item.name, value)
            damaged = damaged or not valid
    return result, "設定の一部が壊れているため、初期値に戻しました。" if damaged else None


def save_settings(settings: Settings) -> None:
    """設定を保存する。失敗しても、曲の編集には影響しないため続ける。"""
    folder = settings_folder()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        content = json.dumps(asdict(settings), ensure_ascii=False, indent="\t") + "\n"
        save(folder / "settings.json", content.encode("utf-8"), overwrite=True)
    except (OSError, FileError):
        pass
