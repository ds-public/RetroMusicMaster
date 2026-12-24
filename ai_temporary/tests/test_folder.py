"""曲フォルダのコマンドと、異常時の保全を確かめる。"""

import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from helpers import SOURCES, TONES

from retro_music_master import storage
from retro_music_master.song import folder

ROOT = Path(__file__).resolve().parents[2]
SONG = "stage1/stage1.rmm.json"


@pytest.fixture
def edit(run):
    """操作を標準入力から渡して編集する。"""

    def execute(revision, *operations, file=SONG):
        content = json.dumps({"operations": operations}).encode()
        arguments = ("edit", file, "--revision", str(revision), "--operations", "-")
        return run(*arguments, stdin=content)

    return execute


@pytest.fixture
def stage(run, edit):
    """音色 lead と旋律が1つある、更新番号3の曲を作る。"""
    assert run("create", SONG, "--name", "ステージ1")[0] == 0
    import_tone(run, 1, "lead")
    track = {"id": "melody", "tone": "lead", "notes": [{"start": 0, "length": 480, "pitch": "C5"}]}
    assert edit(2, {"op": "add_track", "track": track})[0] == 0
    return Path(SONG)


def import_tone(run, revision, identifier, *options, source=None):
    path = source or TONES / f"{identifier}.rtone.json"
    arguments = ("--revision", str(revision), "--id", identifier, "--input", str(path))
    code, document = run("import-tone", SONG, *arguments, *options)
    assert code == 0, document
    return document


def error(result):
    code, document = result
    return code, document["errors"][0]["code"]


def files():
    return {str(path): path.read_bytes() for path in Path().rglob("*") if path.is_file()}


def test_create_and_show(run):
    code, document = run("create", SONG)
    assert code == 0
    assert document["result"] == {
        "file": str(Path(SONG)),
        "revision": 1,
        "saved": True,
        "name": "stage1",
    }
    content = Path(SONG).read_bytes()
    assert b"\r" not in content and not content.startswith(b"\xef\xbb\xbf")
    result = run("show", SONG)[1]["result"]
    assert (result["end"], result["end_at"], result["duration"]) == (1920, "2:1", 2.0)
    assert (result["tracks"], result["tones"]) == ([], [])


def test_create_refuses_unsafe_places(run, stage):
    before = files()
    assert error(run("create", SONG)) == (3, "file_exists")
    assert error(run("create", "stage1/other.rmm.json")) == (3, "file_exists")
    assert error(run("create", "a/b/c.rmm.json")) == (3, "write_failed")
    assert error(run("create", "song.json")) == (2, "invalid_argument")
    assert error(run("create", "new/a.rmm.json", "--name", "")) == (1, "out_of_range")
    assert run("create", "new/a.rmm.json", "--dry-run")[1]["result"]["saved"] is False
    assert files() == before and not Path("new").exists()


def test_all_sources_can_be_imported(run):
    run("create", SONG)
    for revision, (identifier, source) in enumerate(SOURCES.items(), 1):
        document = import_tone(run, revision, identifier)
        assert document["result"]["tones"][0]["source"] == source
        codes = [warning["code"] for warning in document["warnings"]]
        assert codes == (["unknown_pitch"] if identifier == "sample" else [])
    result = run("show", SONG)[1]["result"]
    assert all(tone["available"] for tone in result["tones"])
    modes = {tone["id"]: tone["pitch_mode"] for tone in result["tones"]}
    assert (modes["noise"], modes["sample"], modes["pluck"]) == ("unpitched", "unknown", "pitched")
    assert "data" not in json.dumps(result)
    assert [item["code"] for item in run("check", SONG)[1]["warnings"]] == ["unknown_pitch"]


def test_show_filters(run, edit, stage):
    edit(3, {"op": "copy_notes", "track": "melody", "from": 0, "to": "2:1", "at": "2:1"})
    overview = run("show", SONG)[1]["result"]["tracks"][0]
    assert overview["note_count"] == 2 and "notes" not in overview
    track = run("show", SONG, "--from", "2:1", "--to", "3:1")[1]["result"]["tracks"][0]
    assert track["notes"] == [
        {"id": "n2", "start": 1920, "length": 480, "pitch": 72, "velocity": 100,
         "at": "2:1", "note": "C5"}
    ]
    assert len(run("show", SONG, "--track", "melody")[1]["result"]["tracks"][0]["notes"]) == 2
    for target, value in (("volume", 0.5), ("melody.pan", 0), ("n2.start", 1920), ("revision", 4)):
        assert run("show", SONG, "--target", target)[1]["result"]["value"] == value
    assert run("show", SONG, "--target", "n2")[1]["result"]["value"]["track"] == "melody"
    assert error(run("show", SONG, "--track", "melodi")) == (1, "unknown_reference")
    assert error(run("show", SONG, "--target", "x.y")) == (1, "unknown_reference")
    assert error(run("show", SONG, "--from", "1:9")) == (2, "invalid_argument")
    assert error(run("show", SONG, "--from", "480", "--to", "480")) == (2, "invalid_argument")
    assert error(run("show", SONG, "--from", "0", "--target", "n1")) == (2, "invalid_argument")


def test_set_option(run, stage):
    code, document = run(
        "edit", SONG, "--revision", "3",
        "--set", "n1.pitch=F5", "--set", "melody.volume=0.8", "--set", "name=100",
        "--set", "loop_start=1:2", "--set", "melody.mode=mono",
    )  # fmt: skip
    assert code == 0
    assert document["result"]["revision"] == 4
    after = {item["path"]: item["after"] for item in document["result"]["changed"]}
    assert after == {
        "n1.pitch": 77, "melody.volume": 0.8, "name": "100", "loop_start": 480,
        "melody.mode": "mono",
    }  # fmt: skip
    assert error(run("edit", SONG, "--revision", "4")) == (2, "invalid_argument")
    assert error(run("edit", SONG, "--revision", "4", "--set", "volume")) == (2, "invalid_argument")
    assert error(run("edit", SONG, "--set", "volume=1")) == (2, "invalid_argument")


def test_failed_edits_change_nothing(run, edit, stage):
    before = files()
    note = {"start": 0, "length": 480, "pitch": "C5"}
    good = {"op": "set", "path": "volume", "value": 1}
    code, document = edit(3, good, {"op": "add_notes", "track": "melody", "notes": [note]})
    assert code == 1
    assert document["errors"][0]["operation"] == 2
    assert error(edit(2, good)) == (6, "revision_conflict")
    assert edit(2, good)[1]["errors"][0]["allowed"] == 3
    arguments = ("edit", SONG, "--revision", "3", "--operations")
    assert error(run(*arguments, "-", stdin=b"{")) == (1, "invalid_json")
    assert error(run(*arguments, "-", stdin=b"[]")) == (1, "invalid_type")
    assert error(run(*arguments, "-", stdin=b"{}")) == (1, "missing_field")
    assert error(run(*arguments, "none.json")) == (3, "file_not_found")
    assert error(run("show", "none/none.rmm.json")) == (3, "file_not_found")
    assert files() == before


def test_rerun_does_not_duplicate_notes(edit, stage):
    added = {"op": "add_notes", "track": "melody",
             "notes": [{"start": 480, "length": 10, "pitch": 60}]}  # fmt: skip
    assert edit(3, added)[0] == 0
    content = stage.read_bytes()
    assert error(edit(3, added)) == (6, "revision_conflict")
    assert stage.read_bytes() == content


def test_dry_run_changes_nothing(run, stage):
    before = files()
    code, document = run("edit", SONG, "--revision", "3", "--set", "volume=1", "--dry-run")
    assert (code, document["result"]["saved"], document["result"]["revision"]) == (0, False, 3)
    import_tone(run, 3, "bass", "--dry-run")
    assert run("copy", SONG, "--output", "b/b.rmm.json", "--dry-run")[0] == 0
    assert files() == before and not Path("b").exists()


def test_handoff_keeps_both_changes(run, edit, stage, tmp_path):
    """要件定義書の受け渡しの例。人間の編集は、同じ処理を使う操作で模す。"""
    def line(pitch):
        return [{"start": n * 480, "length": 480, "pitch": pitch} for n in range(16)]

    edit(
        3,
        {"op": "remove_notes", "ids": ["n1"]},
        {"op": "add_notes", "track": "melody", "notes": line(72)},
        {"op": "add_track", "track": {"id": "backing", "tone": "lead", "notes": line(48)}},
    )
    before = {n["id"]: n for t in json.loads(stage.read_bytes())["tracks"] for n in t["notes"]}
    last = run("show", SONG, "--target", "melody")[1]["result"]["value"]["notes"][7]
    assert last["at"] == "2:4"
    changed = {"id": last["id"], "pitch": last["pitch"] + 1, "length": last["length"] // 2}
    assert edit(4, {"op": "update_notes", "notes": [changed]})[0] == 0
    # 古い番号のままでは編集できず、読み直すと続けられる
    move = {"op": "move_notes", "track": "backing", "from": "4:1", "to": "5:1", "semitones": 5}
    assert error(edit(4, move)) == (6, "revision_conflict")
    revision = run("show", SONG)[1]["result"]["revision"]
    assert edit(revision, move)[0] == 0
    after = {n["id"]: n for t in json.loads(stage.read_bytes())["tracks"] for n in t["notes"]}
    expected = {key: dict(value) for key, value in before.items()}
    expected[last["id"]].update(pitch=73, length=240)
    for item in expected.values():
        if item["pitch"] == 48 and item["start"] >= 5760:
            item["pitch"] = 53
    assert after == expected
    # 音色の原本がなくても、移動した先で同じ曲として開ける
    shutil.move("stage1", tmp_path / "別の 場所")
    code, document = run("show", "別の 場所/stage1.rmm.json")
    assert code == 0 and document["warnings"] == []
    assert document["result"]["tones"][0]["available"]


def test_import_several_tones_at_once(run, stage):
    def inputs(*names):
        return [item for name in names for item in ("--input", str(TONES / f"{name}.rtone.json"))]

    start = ("import-tone", SONG, "--revision")
    before = files()
    # 1つでも誤りがあれば、何も登録しない
    assert error(run(*start, "3", *inputs("bass", "lead"))) == (1, "duplicate_id")
    assert error(run(*start, "3", *inputs("bass", "bass"))) == (2, "invalid_argument")
    assert error(run(*start, "3", "--id", "a", *inputs("bass", "bell"))) == (2, "invalid_argument")
    shutil.copy(TONES / "bass.rtone.json", "Bass 1.rtone.json")
    code, document = run(*start, "3", "--input", "Bass 1.rtone.json")
    assert code == 2 and "--id を指定" in document["errors"][0]["message"]
    Path("Bass 1.rtone.json").unlink()
    assert files() == before

    code, document = run(*start, "3", *inputs("bass", "bell"))
    assert code == 0 and document["result"]["revision"] == 4
    assert [tone["id"] for tone in document["result"]["tones"]] == ["bass", "bell"]
    names = ("--id", "low", "--id", "high")
    code, document = run(*start, "4", *names, *inputs("bass", "bell"))
    tones = document["result"]["tones"]
    assert [(tone["id"], tone["source"]) for tone in tones] == [("low", "opn"), ("high", "dx7")]
    # まとめて差し替える
    code, document = run(*start, "5", "--replace", *names, *inputs("bell", "bass"))
    assert (code, document["result"]["revision"]) == (0, 6)
    assert [tone["source"] for tone in document["result"]["tones"]] == ["dx7", "opn"]
    assert run("check", SONG)[0] == 0


def test_replacing_a_tone_keeps_assignment(run, stage):
    old = next(Path("stage1/tones").iterdir())
    arguments = ("--revision", "3", "--id", "lead", "--input", str(TONES / "organ.rtone.json"))
    assert error(run("import-tone", SONG, *arguments)) == (1, "duplicate_id")
    code, document = run("import-tone", SONG, *arguments, "--replace")
    assert (code, document["result"]["replaced"], document["result"]["revision"]) == (0, True, 4)
    assert run("show", SONG, "--target", "melody.tone")[1]["result"]["value"] == "lead"
    assert old.exists()
    unregistered = ("--revision", "4", "--id", "led", "--input", arguments[-1], "--replace")
    code, document = run("import-tone", SONG, *unregistered)
    assert (code, document["errors"][0]["suggestion"]) == (1, "lead")


def test_clean_removes_only_unused_tones(run, stage):
    old = next(Path("stage1/tones").iterdir())
    import_tone(run, 3, "lead", "--replace", source=TONES / "organ.rtone.json")
    Path("stage1/tones/memo.txt").write_text("x")
    assert error(run("clean", SONG, "--revision", "3")) == (6, "revision_conflict")
    dry = run("clean", SONG, "--revision", "4", "--dry-run")[1]["result"]
    assert dry["removed"] == [old.name] and old.exists()
    assert run("clean", SONG, "--revision", "4")[1]["result"]["removed"] == [old.name]
    assert not old.exists() and len(list(Path("stage1/tones").iterdir())) == 2
    assert run("show", SONG)[1]["warnings"] == []


def test_copy_includes_used_tones_only(run, edit, stage):
    import_tone(run, 3, "lead", "--replace", source=TONES / "organ.rtone.json")
    code, document = run("copy", SONG, "--output", "copy/copy.rmm.json")
    assert (code, document["result"]["revision"]) == (0, 1)
    assert [path.name for path in Path("copy/tones").iterdir()] == document["result"]["tones"]
    original, copied = (json.loads(Path(p).read_bytes()) for p in (SONG, "copy/copy.rmm.json"))
    assert {**copied, "revision": 4} == original
    assert error(run("copy", SONG, "--output", "stage1/b.rmm.json")) == (3, "file_exists")
    # 複製した後の編集は、元の曲に影響しない
    content = stage.read_bytes()
    assert edit(1, {"op": "set", "path": "volume", "value": 1}, file="copy/copy.rmm.json")[0] == 0
    assert stage.read_bytes() == content


@pytest.mark.parametrize("damage", ["missing", "broken", "edited", "folder"])
def test_damaged_tones_can_be_replaced(run, edit, stage, damage):
    path = next(Path("stage1/tones").iterdir())
    original = path.read_bytes()
    if damage == "broken":
        path.write_bytes(b"{")
    elif damage == "edited":
        path.write_bytes(original.replace(b'"duty": 25', b'"duty": 50'))
    else:
        path.unlink()
        if damage == "folder":
            path.parent.rmdir()
    for command in ("show", "check"):
        code, document = run(command, SONG)
        assert (code, document["warnings"][0]["code"]) == (0, "tone_unavailable")
    assert edit(3, {"op": "set", "path": "volume", "value": 1})[0] == 0
    assert run("copy", SONG, "--output", "b/b.rmm.json")[1]["result"]["tones"] == []
    # 同じ音色を登録し直しても復旧できる
    import_tone(run, 4, "lead", "--replace")
    assert path.read_bytes() == original
    assert run("show", SONG)[1]["warnings"] == []


def test_line_endings_do_not_affect_tone_hash(run, stage):
    path = next(Path("stage1/tones").iterdir())
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert run("show", SONG)[1]["warnings"] == []
    source = Path("crlf.rtone.json")
    source.write_bytes(b"\xef\xbb\xbf" + (TONES / "bass.rtone.json").read_bytes().replace(b"\n", b"\r\n"))
    saved = import_tone(run, 3, "bass", source=source)["result"]["tones"][0]["file"]
    assert Path("stage1/tones", saved).read_bytes() == (TONES / "bass.rtone.json").read_bytes()


def _broken_tones():
    lead = json.loads((TONES / "lead.rtone.json").read_bytes())
    pluck = json.loads((TONES / "pluck.rtone.json").read_bytes())
    tone, sample = lead["tone"], pluck["tone"]
    yield "syntax", b"{"
    yield "format", {**lead, "format": "x"}
    yield "version", {**lead, "version": 2}
    yield "extra", {**lead, "extra": 1}
    yield "name", {**lead, "name": "a\nb"}
    yield "reference", {**lead, "reference": {"note": "A4", "frequency": 442}}
    yield "pitch_mode", {**lead, "pitch_mode": "unpitched"}
    yield "mode_type", {**lead, "pitch_mode": []}
    yield "tone_type", {**lead, "tone": []}
    yield "source", {**lead, "tone": {**tone, "source": ["psg"]}}
    yield "range", {**lead, "tone": {**tone, "duty": 100}}
    yield "missing", {**lead, "tone": {k: v for k, v in tone.items() if k != "duty"}}
    yield "envelope", {**lead, "tone": {**tone, "envelope": 1}}
    yield "region", {**pluck, "tone": {**sample, "end": 1}}
    yield "base64", {**pluck, "tone": {**sample, "sample": {**sample["sample"], "data": "!!!!"}}}
    yield "data", {**pluck, "tone": {**sample, "sample": {**sample["sample"], "data": None}}}


@pytest.mark.parametrize(
    "content", [pytest.param(item[1], id=item[0]) for item in _broken_tones()]
)
def test_invalid_tones_are_rejected(run, stage, content):
    before = files()
    data = content if isinstance(content, bytes) else json.dumps(content).encode()
    Path("bad.json").write_bytes(data)
    before["bad.json"] = data
    arguments = ("--revision", "3", "--id", "bad", "--input", "bad.json")
    code, document = run("import-tone", SONG, *arguments)
    assert (code, document["errors"][0]["code"]) == (1, "invalid_tone")
    assert document["errors"][0]["file"] == "bad.json"
    assert files() == before


@pytest.mark.parametrize("identifier", ["Lead", "con", "../x", ""])
def test_invalid_tone_ids(run, stage, identifier):
    source = str(TONES / "bass.rtone.json")
    result = run("import-tone", SONG, "--revision", "3", "--id", identifier, "--input", source)
    assert error(result) == (2, "invalid_argument")


def test_damaged_songs_are_not_modified(run, stage):
    stage.write_bytes(stage.read_bytes()[:-20])
    content = stage.read_bytes()
    for arguments in (("show", SONG), ("edit", SONG, "--revision", "3", "--set", "volume=1")):
        code, document = run(*arguments)
        assert (code, document["errors"][0]["code"]) == (1, "invalid_json")
        assert document["errors"][0]["file"] == str(Path(SONG))
        assert document["errors"][0]["line"] > 1
    assert stage.read_bytes() == content


def test_engine_version_change_is_reported(run, stage):
    stage.write_bytes(stage.read_bytes().replace(b'"0.3.0"', b'"0.2.0"'))
    assert run("show", SONG)[1]["warnings"][0]["code"] == "engine_version_changed"
    code, document = run("edit", SONG, "--revision", "3", "--set", "volume=1")
    assert (code, document["warnings"][0]["code"]) == (0, "engine_version_changed")
    assert run("show", SONG)[1]["warnings"] == []


@pytest.mark.parametrize("step", ["fsync", "replace"])
def test_interrupted_save_keeps_song(run, stage, monkeypatch, step):
    before = files()

    def fail(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(storage.os, step, fail)
    result = run("edit", SONG, "--revision", "3", "--set", "volume=1")
    assert error(result) == (3, "write_failed")
    assert files() == before


def test_interrupted_import_keeps_song(run, stage, monkeypatch):
    before = files()
    save = folder.save

    def fail(path, *arguments, **options):
        if path.name.endswith(".rmm.json"):
            raise storage.file_error("write_failed", path, "試験用の失敗")
        save(path, *arguments, **options)

    monkeypatch.setattr(folder, "save", fail)
    arguments = ("--revision", "3", "--id", "bass", "--input", str(TONES / "bass.rtone.json"))
    assert error(run("import-tone", SONG, *arguments)) == (3, "write_failed")
    # 参照されない音色だけが残り、元の曲と音色は変わらない
    after = files()
    assert {path: after[path] for path in before} == before
    assert error(run("copy", SONG, "--output", "b/b.rmm.json")) == (3, "write_failed")
    assert not Path("b").exists()


def test_locked_song_is_retried(run, stage):
    """他のプログラムが曲を開いている間は待ち、閉じられたら保存できる。"""
    if os.name != "nt":
        pytest.skip("Windows 専用")
    with ThreadPoolExecutor() as pool, open(stage, "rb") as file:
        pool.submit(lambda: (__import__("time").sleep(0.3), file.close()))
        assert run("edit", SONG, "--revision", "3", "--set", "volume=1")[0] == 0


def test_simultaneous_edits_keep_one_winner(stage, tmp_path):
    def execute(number):
        command = [sys.executable, "-I", "-X", "utf8", "-m", "retro_music_master", "edit", SONG]
        arguments = ["--revision", "3", "--set", f"melody.memo=edit{number}"]
        completed = subprocess.run([*command, *arguments], cwd=tmp_path, capture_output=True)
        return completed.returncode

    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(execute, range(8)))
    assert sorted(codes) == [0] + [6] * 7
    saved = json.loads(stage.read_bytes())
    assert saved["revision"] == 4
    assert saved["tracks"][0]["memo"] == f"edit{codes.index(0)}"
    assert [path.name for path in stage.parent.iterdir()] == ["stage1.rmm.json", "tones"]
