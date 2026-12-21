"""開いている曲が、外部で変わっていないかを調べる。画面のライブラリには依存しない。"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path

from retro_music_master.issues import FileError, Issue, IssueError
from retro_music_master.song.document import Song
from retro_music_master.song.folder import Tone, load_song, load_tones


class Change(Enum):
    NONE = auto()
    UPDATED = auto()
    INVALID = auto()
    MISSING = auto()


@dataclass(frozen=True)
class Content:
    """読み込んだ曲と音色。problems には、使えない音色の理由を ID ごとに入れる。"""

    song: Song
    tones: Mapping[str, Tone]
    problems: Mapping[str, Issue] = field(default_factory=dict)


class DiskSong:
    """最後に読んだ曲を覚え、現在のファイルと比べる。"""

    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        self.error: IssueError | None = None
        self._seen: object = None
        self._missing = False

    def load(self) -> Content:
        """読み込み、以後の比較の基準にする。"""
        signature = self._signature()
        content = self._read()
        self._seen = signature
        return content

    def poll(self) -> tuple[Change, Content | None]:
        """前回に調べたときから変わった場合だけ、その種類と内容を返す。"""
        signature = self._signature()
        if signature == self._seen:
            self._missing = False
            return Change.NONE, None
        self.error = None
        try:
            content = self._read()
        except FileError as error:
            if self.path.exists():
                # 書き込みの途中などで読めない場合は、次の機会に読み直す
                return Change.NONE, None
            # 削除してから作り直す保存方法もあるため、次も見つからない場合だけ知らせる
            if not self._missing:
                self._missing = True
                return Change.NONE, None
            self.error, self._seen = error, signature
            return Change.MISSING, None
        except IssueError as error:
            self.error, self._seen = error, signature
            return Change.INVALID, None
        self._missing = False
        # 読んでいる間に書き換えられた場合は、次の機会にもう一度調べる
        self._seen = signature
        return Change.UPDATED, content

    def _read(self) -> Content:
        song = load_song(self.path)
        tones, warnings = load_tones(self.path, song)
        problems = {issue.details["path"].partition(".")[2]: issue for issue in warnings}
        return Content(song, tones, problems)

    def _signature(self) -> object:
        try:
            status = self.path.stat()
        except OSError:
            return "missing"
        try:
            # 足りない音色が後から置かれたことも分かるようにする
            tones = (self.path.parent / "tones").stat().st_mtime_ns
        except OSError:
            tones = 0
        return status.st_mtime_ns, status.st_size, status.st_ino, tones
