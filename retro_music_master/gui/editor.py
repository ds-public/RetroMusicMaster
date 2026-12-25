"""編集中の曲と、その履歴、保存。画面のライブラリには依存しない。"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from retro_music_master.gui.disk import Content
from retro_music_master.issues import Issue, IssueError
from retro_music_master.song.document import Song, new_song
from retro_music_master.song.fields import MANAGED_FIELDS
from retro_music_master.song.folder import (
    Change,
    Tone,
    create_song,
    load_song,
    update_song,
    with_tone,
)
from retro_music_master.song.operations import Edited, apply_operations

_MAXIMUM_STEPS = 200


@dataclass(frozen=True)
class Draft:
    """控えとして残す、未保存の内容。"""

    path: Path | None
    revision: int
    song: Song
    # まだ曲フォルダに保存していない音色
    tones: tuple[Tone, ...]


class Editor:
    """1つの曲を編集する。曲の内容は書き換えず、変更のたびに新しい曲を作る。"""

    def __init__(self, content: Content | None = None) -> None:
        # まだ保存していない曲では None とする
        self.path: Path | None = None
        self.content = content or Content(new_song("新しい曲"), {})
        # 聞き比べに使う、開いた時点か、外部の更新を最後に読み込んだ時点の内容
        self.original = self.content
        self._saved: Song = self.content.song
        self._undo: list[Content] = []
        self._redo: list[Content] = []

    @property
    def song(self) -> Song:
        return self.content.song

    @property
    def revision(self) -> int:
        """編集の元にした、保存されている曲の更新番号。"""
        return self._saved["revision"]

    @property
    def dirty(self) -> bool:
        return not same_song(self.song, self._saved)

    def is_saved(self, content: Content) -> bool:
        """読み直した内容が、最後に読み書きした内容と同じかを返す。"""
        return (
            content.song["revision"] == self.revision
            and same_song(content.song, self._saved)
            and content.problems.keys() == self.content.problems.keys()
        )

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    # ---- 読み込み ----

    def open(self, path: Path, content: Content) -> None:
        """別の曲を開く。履歴は引き継がない。"""
        self.path = path
        self.content = self.original = content
        self._saved = content.song
        self._undo, self._redo = [], []

    def reload(self, content: Content) -> None:
        """外部で更新された内容にする。取り消しで、前の内容に戻せる。"""
        self._saved = content.song
        self.original = content
        self._push(content)

    def restore(self, draft: Draft, saved: Content | None) -> None:
        """控えの内容を、未保存の変更として開く。saved は、保存されている今の内容とする。"""
        self.path = draft.path
        tones = dict(saved.tones) if saved else {}
        tones.update({tone.entry["id"]: tone for tone in draft.tones})
        # 控えの後で差し替えられた音色は、登録の内容と合わないため使わない
        entries = {tone["id"]: tone for tone in draft.song["tones"]}
        tones = {name: tone for name, tone in tones.items() if entries.get(name, {}).get("file") == tone.entry["file"]}
        problems = {
            name: Issue(
                "tone_unavailable",
                f"音色「{name}」を使えません。差し替えてください。",
                {"path": f"tones.{name}"},
            )
            for name in entries
            if name not in tones
        }
        content = Content(draft.song, tones, problems)
        self.original = saved or content
        self._saved = {
            **(saved.song if saved else new_song(draft.song["name"])),
            "revision": draft.revision,
        }
        self.content = content
        self._undo, self._redo = ([saved] if saved else []), []

    # ---- 編集 ----

    def apply(self, operations: list[dict[str, Any]], tones: Iterable[Tone] = ()) -> Edited:
        """コマンドと同じ操作で変える。誤りがあれば何も変えず、ContentError にする。

        tones を渡すと、その登録と操作を 1 回の編集とする。操作は、音色だけを登録するなら空でよい。
        """
        content = self.content
        for tone in tones:
            content = _with_tone(content, tone)
        if operations:
            edited = apply_operations(content.song, operations, content.tones)
        else:
            edited = Edited(content.song)
        if not same_song(edited.song, self.song):
            self._push(self._with_song(edited.song, content))
        return edited

    def set_tone(self, tone: Tone) -> None:
        """音色を登録する。同じ ID があれば差し替える。"""
        content = _with_tone(self.content, tone)
        self._push(Content(_shared(self.song, content.song), content.tones, content.problems))

    def undo(self) -> bool:
        return self._travel(self._undo, self._redo)

    def redo(self) -> bool:
        return self._travel(self._redo, self._undo)

    # ---- 保存 ----

    def save(self) -> None:
        """開いた曲を更新する。外部で更新されていれば RevisionError にする。"""
        assert self.path
        if not self.path.exists():
            # 削除や移動の後でも、元の場所に作り直せるようにする
            self._stored(create_song(self.path, self.song, self._tones(), False))
            return
        change = Change(self.song, self._tones())
        self._stored(update_song(self.path, self.revision, lambda _: change))

    def overwrite(self) -> None:
        """外部の更新を残さず、この画面の内容で保存する。"""
        assert self.path
        current = load_song(self.path)
        # 外部で加えられた音符の番号を、別の音符に使わない
        number = max(current["next_note"], self.song["next_note"])
        change = Change({**self.song, "next_note": number}, self._tones())
        self._stored(update_song(self.path, current["revision"], lambda _: change))

    def save_as(self, path: Path) -> None:
        """別の曲フォルダに保存し、以後はそちらを編集する。"""
        song = create_song(path, self.song, self._tones(), False)
        self.path = path.resolve()
        self._stored(song)

    def draft(self) -> Draft:
        """控えに残す内容を返す。"""
        saved = {tone["file"] for tone in self._saved["tones"]} if self.path else set()
        tones = tuple(tone for tone in self._tones() if tone.entry["file"] not in saved)
        return Draft(self.path, self.revision, self.song, tones)

    # ---- 内部の処理 ----

    def _tones(self) -> tuple[Tone, ...]:
        """登録中の音色のうち、使えるものを返す。"""
        tones = self.content.tones
        return tuple(tones[item["id"]] for item in self.song["tones"] if item["id"] in tones)

    def _with_song(self, song: Song, content: Content) -> Content:
        names = {tone["id"] for tone in song["tones"]}

        def used[Item](items: Mapping[str, Item]) -> Mapping[str, Item]:
            return items if names >= items.keys() else {n: items[n] for n in items if n in names}

        return Content(_shared(self.song, song), used(content.tones), used(content.problems))

    def _push(self, content: Content) -> None:
        self._undo.append(self.content)
        del self._undo[:-_MAXIMUM_STEPS]
        self._redo.clear()
        self._show(content)

    def _travel(self, source: list[Content], other: list[Content]) -> bool:
        if not source:
            return False
        other.append(self.content)
        self._show(source.pop())
        return True

    def _show(self, content: Content) -> None:
        """管理用の項目を、保存されている曲に合わせる。音符の番号は、使った分を戻さない。"""
        number = max(content.song["next_note"], self.song["next_note"], self._saved["next_note"])
        song = {**content.song, "next_note": number, "revision": self.revision}
        self.content = Content(song, content.tones, content.problems)

    def _stored(self, song: Song) -> None:
        self._saved = _shared(self.song, song)
        self.content = Content(self._saved, self.content.tones, self.content.problems)


def _with_tone(content: Content, tone: Tone) -> Content:
    name = tone.entry["id"]
    problems = {key: item for key, item in content.problems.items() if key != name}
    return Content(with_tone(content.song, tone), {**content.tones, name: tone}, problems)


def same_song(first: Song, second: Song) -> bool:
    """ツールが管理する項目を除いて、内容が同じかを返す。"""
    return all(first[name] == second[name] for name in first if name not in MANAGED_FIELDS)


def first_message(error: IssueError, limit: int = 3) -> str:
    """画面に収まる数の理由をまとめる。"""
    messages = [issue.message for issue in error.issues[:limit]]
    if len(error.issues) > limit:
        messages.append(f"ほか {len(error.issues) - limit} 件")
    return "\n".join(messages)


def _shared(before: Song, after: Song) -> Song:
    """変わっていない音符とトラックに前の曲のものを使い、履歴が使うメモリを抑える。"""
    old_tracks = {track["id"]: track for track in before["tracks"]}
    tracks = []
    for track in after["tracks"]:
        old = old_tracks.get(track["id"])
        if old is None:
            tracks.append(track)
        elif old == track:
            tracks.append(old)
        else:
            notes = {note["id"]: note for note in old["notes"]}
            shared = [
                notes[note["id"]] if notes.get(note["id"]) == note else note
                for note in track["notes"]
            ]
            tracks.append({**track, "notes": shared})
    return {**after, "tracks": tracks}
