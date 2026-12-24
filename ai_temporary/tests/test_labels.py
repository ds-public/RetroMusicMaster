"""音色の表示名の引き継ぎ、変更、差し替えを確かめる。"""

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QInputDialog

from retro_music_master.gui.dialogs import KeysDialog
from retro_music_master.issues import ContentError
from retro_music_master.song.document import new_song, validate
from retro_music_master.song.folder import import_tone, load_song, load_tones, tone_names, with_tone
from retro_music_master.song.operations import apply_operations
from retro_music_master.song.presets import PRESET_FOLDER, load_presets

PIANO = PRESET_FOLDER / "FM" / "001_piano.rtone.json"
PCM_PIANO = PRESET_FOLDER / "PCM" / "001_pcm_piano.rtone.json"
BRIGHT = PRESET_FOLDER / "FM" / "002_bright_piano.rtone.json"
LEAD = PRESET_FOLDER / "Standard" / "lead.rtone.json"


def register(*sources):
    """音色を登録した曲と、その音色を返す。"""
    song, tones = new_song("試験"), {}
    for name, path in sources:
        tones[name] = import_tone(name, path)
        song = with_tone(song, tones[name])
    return song, tones


def rename(song, name, label):
    return apply_operations(song, [{"op": "set_tone_name", "id": name, "name": label}]).song


def test_presets_keep_their_names():
    song, tones = register(("piano", PIANO), ("pcm_piano", PCM_PIANO), ("lead", LEAD))
    # 名前は音色 JSON にあるため、曲には書かない
    assert all("name" not in tone for tone in song["tones"])
    # 同じ名前は、番号で見分ける
    assert tone_names(song, tones) == {"piano": "ピアノ", "pcm_piano": "ピアノ 2", "lead": "リード"}


def old_tone(tmp_path, stem, source=PIANO, **changes):
    """版 1 の音色を作る。name はファイル名と同じで、memo はない。"""
    document = json.loads(source.read_text(encoding="utf-8"))
    del document["memo"]
    document |= {"version": 1, "name": stem}
    document["tone"] |= changes
    path = tmp_path / f"{stem}.rtone.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_old_tones(tmp_path):
    """版 1 の音色も、今のプリセット音色と同じ音なら、同じ名前で示す。"""
    song, tones = register(
        ("mine", old_tone(tmp_path, "001_piano")),
        ("edited", old_tone(tmp_path, "002_bright_piano", BRIGHT, volume=0.5)),
        ("other", old_tone(tmp_path, "my_tone")),
    )
    assert list(tone_names(song, tones).values()) == ["ピアノ", "002_bright_piano", "my_tone"]
    # 音色のファイルを読めなければ、ID で示す
    assert list(tone_names(song, {}).values()) == ["mine", "edited", "other"]


def test_songs_saved_with_label():
    song, tones = register(("piano", PIANO))
    old = validate({**song, "tones": [{**song["tones"][0], "label": "主役"}]})
    assert old["tones"][0]["name"] == "主役" and "label" not in old["tones"][0]


def test_same_sound_is_registered_once(window, tmp_path):
    """名前だけが違う以前のプリセット音色を、もう一度登録しない。"""
    window._session.set_tone("piano", old_tone(tmp_path, "001_piano"))
    count = len(window._state.song["tones"])
    window._tones.register_preset(next(p for p in load_presets("FM") if p.path == PIANO))
    assert len(window._state.song["tones"]) == count and "登録済み" in window._notice.text()


def test_rename_and_restore():
    song, tones = register(("piano", PIANO))
    renamed = rename(song, "piano", "主旋律のピアノ")
    assert tone_names(renamed, tones) == {"piano": "主旋律のピアノ"}
    assert renamed["tones"][0] == {**song["tones"][0], "name": "主旋律のピアノ"}
    # null では元の名前に戻る
    cleared = rename(renamed, "piano", None)
    assert "name" not in cleared["tones"][0] and tone_names(cleared, tones) == {"piano": "ピアノ"}


@pytest.mark.parametrize(
    ("name", "label", "code"),
    [("piano", " ", "out_of_range"), ("piano", "a\nb", "out_of_range"),
     ("piano", 1, "invalid_type"), ("none", "a", "unknown_reference")],
)  # fmt: skip
def test_wrong_labels(name, label, code):
    song, _ = register(("piano", PIANO))
    with pytest.raises(ContentError) as caught:
        rename(song, name, label)
    assert caught.value.issues[0].code == code


def test_replacing_keeps_names_given_by_the_user():
    song, _ = register(("piano", PIANO))
    bright = import_tone("piano", BRIGHT)
    tones = {"piano": bright}
    assert tone_names(with_tone(song, bright), tones) == {"piano": "明るいピアノ"}
    renamed = with_tone(rename(song, "piano", "主役"), bright)
    assert tone_names(renamed, tones) == {"piano": "主役"}


def test_commands(run):
    run("create", "town/town.rmm.json", "--name", "町")
    path = "town/town.rmm.json"
    code, document = run("import-tone", path, "--revision", "1", "--input", str(PIANO))
    assert code == 0 and document["result"]["tones"][0]["name"] == "ピアノ"
    Path("edit.json").write_text(
        json.dumps({"operations": [{"op": "set_tone_name", "id": "piano", "name": "伴奏"}]}),
        encoding="utf-8",
    )
    code, document = run("edit", path, "--revision", "2", "--operations", "edit.json")
    assert code == 0, document
    shown = run("show", path)[1]["result"]["tones"][0]
    assert (shown["id"], shown["name"]) == ("piano", "伴奏")


def test_names_in_the_window(window, monkeypatch, tmp_path):
    state, tones, tracks = window._state, window._tones, window._tracks
    window._session.set_tone("piano", PIANO)
    window._session.set_tone("pcm_piano", PCM_PIANO)
    names = [tones._table.item(row, 0).text() for row in range(tones._table.rowCount())]
    assert names[-2:] == ["ピアノ", "ピアノ 2"]
    melody = state.song["tracks"][0]
    tracks.set_value(melody, "tone", "pcm_piano")
    assert tracks._table.item(0, 3).text() == "ピアノ 2"
    assert "pcm_piano" in tracks._table.item(0, 3).toolTip()

    # 表示名を変えても、割り当ては変わらない
    tones._table.selectRow(len(names) - 1)
    answers = iter(("鍵盤", "", "ピアノ"))
    monkeypatch.setattr(QInputDialog, "getText", lambda *_, **__: (next(answers), True))
    tones.rename()
    assert tracks._table.item(0, 3).text() == "鍵盤"
    assert state.song["tracks"][0]["tone"] == "pcm_piano"
    window._session.undo()
    assert state.tone_names["pcm_piano"] == "ピアノ 2"
    window._session.redo()
    tones.rename()
    assert state.tone_names["pcm_piano"] == "ピアノ 2"

    # 鍵の割り当ての画面でも表示名を示し、音色 ID を返す
    drum = next(track for track in state.song["tracks"] if track["type"] == "drum")
    dialog = KeysDialog(window, drum, state.tone_names)
    box = dialog.table.cellWidget(0, 1)
    assert box.findText("ピアノ 2") >= 0
    assert dialog.values() == drum["keys"]
    box.setCurrentIndex(box.findText("ピアノ"))
    assert dialog.values()[0]["tone"] == "piano"


def test_renamed_tones_survive_saving_and_recovery(window, song):
    state, session = window._state, window._session
    session.set_tone("piano", PIANO)
    state.apply([{"op": "set_tone_name", "id": "piano", "name": "鍵盤"}])
    # 未保存の控えから戻しても、名前を変えた音色を使える
    editor = session.editor
    editor.restore(editor.draft(), None)
    assert "piano" in editor.content.tones
    assert session.save()
    saved = load_song(song)
    assert saved["tones"][-1]["name"] == "鍵盤"
    assert "piano" in load_tones(song, saved)[0]
