"""info の内容が、実際の検証と操作に一致することを確かめる。"""

import json
from pathlib import Path

import pytest
from helpers import song

from retro_music_master.cli.info import TOPICS
from retro_music_master.issues import ContentError
from retro_music_master.song.operations import apply_operations

ROOT = Path(__file__).resolve().parents[2]
STANDARD_TONES = ROOT / "preset_tones/Standard"


def topic(run, name):
    code, document = run("info", name)
    assert code == 0
    return document["result"]


def accepts(source, path, value):
    try:
        apply_operations(source, [{"op": "set", "path": path, "value": value}])
    except ContentError as error:
        # 曲末との関係など、範囲とは別の理由の誤りは区別する
        return not any(issue.details["path"].startswith(path) for issue in error.issues)
    return True


def test_overview_lists_topics(run):
    result = run("info")[1]["result"]
    assert result["topics"] == TOPICS
    presets = result["tones"]["presets"]
    assert Path(presets["index"]).is_file()
    assert set(presets["groups"]) == {
        path.name for path in (ROOT / "preset_tones").iterdir() if path.is_dir()
    }
    assert run("info", "unknown")[0] == 2


def test_ranges_match_validation(run):
    result = topic(run, "song")
    sections = [("", result["song"]), ("n1.", result["note"])]
    sections += [("melody.", result["track"]["tone"]), ("drums.", result["track"]["drum"])]
    source = song(length=1920, loop_start=None)
    checked = 0
    for prefix, items in sections:
        for name, item in items.items():
            path = prefix + name
            if "min" in item:
                # 曲の長さは、音符を置ける範囲で確かめる
                low = 720 if name == "length" and not prefix else item["min"]
                assert accepts(source, path, low), path
                assert not accepts(source, path, item["min"] - 1), path
                assert not accepts(source, path, item["max"] + 1), path
                checked += 1
            elif item.get("type") == "curve":
                value = item["value"]
                assert accepts(source, path, [[0, value["min"]], [1, value["max"]]])
                assert not accepts(source, path, [[0, value["max"] + 0.1]])
                checked += 1
            elif "values" in item and name != "type":
                assert all(accepts(source, path, value) for value in item["values"])
                checked += 1
    assert checked >= 15


def test_defaults_match_validation(run):
    result = topic(run, "song")
    actual = song()
    for items, values in (
        (result["song"], actual),
        (result["track"]["tone"], actual["tracks"][0]),
        (result["track"]["drum"], actual["tracks"][1]),
    ):
        for name, item in items.items():
            if "default" in item and name not in ("name", "keys", "type"):
                assert values[name] == item["default"], name


def test_operations_match_handlers(run):
    for name, item in topic(run, "operations")["operations"].items():
        arguments = {**item["required"], **item["optional"]}
        # 説明にある項目はすべて受け付け、ない項目は拒否する
        with pytest.raises(ContentError) as caught:
            apply_operations(song(), [{"op": name, **arguments, "extra": 1}])
        unknown = [i.details["path"] for i in caught.value.issues if i.code == "unknown_field"]
        assert unknown == ["extra"]
        for missing in item["required"]:
            rest = {key: value for key, value in arguments.items() if key != missing}
            with pytest.raises(ContentError) as caught:
                apply_operations(song(), [{"op": name, **rest}])
            assert caught.value.issues[0].code == "missing_field"


def test_example_runs_as_written(run, tmp_path):
    example = topic(run, "example")
    for name in ("lead", "pad", "kick"):
        content = (STANDARD_TONES / f"{name}.rtone.json").read_bytes()
        Path(f"{name}.rtone.json").write_bytes(content)
    Path("demo.json").write_text(json.dumps(example["operations_file"]), encoding="utf-8")
    for command in example["commands"]:
        code, document = run(*command.split()[1:])
        assert (code, document.get("warnings")) == (0, []), command
    assert Path("demo.wav").exists()
    result = run("analyze", "demo/demo.rmm.json")[1]["result"]
    assert len(result["bars"]) == 4 and result["clashes"] == []
    assert result["bars"][0]["beats"] == result["bars"][2]["beats"]


def test_example_song_is_valid(run):
    code, document = run("check", str(ROOT / "Samples/field/field.rmm.json"))
    assert (code, document["warnings"]) == (0, [])


def test_trial_findings(run):
    """仕様書を見せていない AI が、試作でつまずいた点。"""
    run("create", "a/a.rmm.json")
    tone = str(STANDARD_TONES / "lead.rtone.json")
    _, document = run("import-tone", "a/a.rmm.json", "--revision", "1", "--id", "lead", "--input", tone)
    assert -40 < document["result"]["tones"][0]["level_db"] < 0
    notes = [{"start": 480 * n, "length": 480, "pitch": 60} for n in range(400)]
    track = {"id": "m", "tone": "lead", "notes": notes}
    operations = {"operations": [{"op": "add_track", "track": track}]}

    def edit(revision, *values, stdin=b""):
        options = [item for value in values for item in ("--set", value)] or ["--operations", "-"]
        return run("edit", "a/a.rmm.json", "--revision", str(revision), *options, stdin=stdin)

    _, document = edit(2, stdin=json.dumps(operations).encode())
    assert document["result"]["added"][0]["notes"][-1] == "n400"
    assert edit(3, "m.volume=.8")[1]["result"]["changed"][0]["after"] == 0.8
    errors = edit(4, "m.pitch_curve=[[0,1],[0,2]]")[1]["errors"]
    assert "step" in errors[0]["message"]
    errors = edit(4, "length=191760")[1]["errors"]
    assert (errors[0]["path"], errors[0]["value"], errors[0]["allowed"]) == ("n400.length", 480, [1, 240])
    errors = edit(4, "length=191520")[1]["errors"]
    assert (errors[0]["path"], errors[0]["value"]) == ("n400.start", 191520)
    assert "tick" in edit(4, "n1.length=1:1")[1]["errors"][0]["message"]
    _, document = run("analyze", "a/a.rmm.json", "--from", "3", "--to", "5", "--score-only")
    assert document["result"]["range_at"] == ["1:1:3", "1:1:5"]


@pytest.mark.parametrize(
    "arguments",
    [
        ("copy", "a.rmm.json", "b.rmm.json"),
        ("info", "x"),
        ("show", "a.rmm.json", "--x"),
        ("show", "a.rmm.json", "--track"),
        ("clean", "a.rmm.json", "--revision", "x"),
        ("render", "a.rmm.json", "--output", "a.wav", "--fade", "x"),
        ("x",),
    ],
)
def test_argument_errors_are_in_japanese(run, arguments):
    code, document = run(*arguments)
    message = document["errors"][0]["message"]
    assert code == 2
    assert not {"the", "argument", "arguments", "invalid", "expected", "choose"} & set(
        message.replace(":", " ").split()
    ), message
