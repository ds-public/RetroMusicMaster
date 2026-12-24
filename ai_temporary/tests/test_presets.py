"""プリセット音色と索引が揃っていて、登録と演奏に使えることを確かめる。"""

import json

import numpy as np
import pytest

from retro_music_master.song.folder import import_tone
from retro_music_master.song.tone import tone_name
from retro_music_master.song.presets import PRESET_FOLDER, PRESET_GROUPS, PRESET_INDEX, load_presets
from retro_music_master.synthesis.analysis import tone_level
from retro_music_master.synthesis.synthesizer import Synthesizer

ITEMS = json.loads(PRESET_INDEX.read_text(encoding="utf-8"))["tones"]
RATE = 44100


@pytest.mark.parametrize("group", PRESET_GROUPS)
def test_index_matches_files(group):
    presets = load_presets(group)
    assert {preset.path for preset in presets} == set((PRESET_FOLDER / group).iterdir())
    numbers = [preset.number for preset in presets]
    assert len(set(numbers)) == len(numbers) and 1 <= min(numbers) and max(numbers) <= (144 if group == "PCM" else 128)
    # 編集元から、どの音色も書き出し直せる
    source = json.loads((PRESET_FOLDER / f"{group}.rsm.json").read_text(encoding="utf-8"))
    assert set(source["tones"]) == {
        item["name"] for item in ITEMS if item["file"].startswith(f"{group}/")
    }


def test_names_make_unique_identifiers():
    names = [tone_name(PRESET_FOLDER / item["file"]) for item in ITEMS]
    assert len(set(names)) == len(names)
    assert all(name[0].isalpha() and len(name) <= 28 for name in names)


@pytest.mark.parametrize("item", ITEMS, ids=lambda item: item["name"])
def test_tone_sounds(item):
    path = PRESET_FOLDER / item["file"]
    tone = import_tone(tone_name(path), path)
    assert path.name == f"{item['name']}.rtone.json"
    # 音色 JSON の名前と説明は、索引に揃える
    assert (tone.document["name"], tone.document["memo"]) == (item["label"], item["description"])
    if not item["file"].startswith("Standard/"):
        assert item["name"].startswith(f"{item['number']:03d}_")
        # 音量は、一覧から選ぶ音色どうしで揃える
        # 短い打楽器と、だんだん大きくなる音は、0.5 秒の平均では小さくなる
        assert item["level_db"] < -14.8
        assert item["level_db"] > (-39 if item["category"] in ("drum", "effect") else -23)
    assert item["source"] == tone.document["tone"]["source"]
    assert item["pitch_mode"] == tone.document["pitch_mode"]
    assert tone_level(tone) == pytest.approx(item["level_db"], abs=0.1)
    if item["file"].startswith("FM/"):
        # メニューに示す音源の名前と合う
        assert item["source"] == "opn"
    if item["file"].startswith("PCM/"):
        assert item["source"] == "pcm"
    wave = Synthesizer(RATE).wave("x", tone.document["tone"], 261.63, RATE)
    assert np.isfinite(wave).all()
    # 重ねた音のずれによる、聞こえない低いうなりがない
    assert abs(float(np.mean(wave))) < 0.02


def test_import_removes_number(run, tmp_path):
    song = tmp_path / "new" / "new.rmm.json"
    run("create", str(song))
    file = next(item["file"] for item in ITEMS if item["name"] == "049_strings")
    code, document = run(
        "import-tone", str(song), "--revision", "1", "--input", str(PRESET_FOLDER / file)
    )
    assert code == 0 and document["result"]["tones"][0]["id"] == "strings"


def test_broken_index_gives_no_presets(monkeypatch, tmp_path):
    index = tmp_path / "preset_tones.json"
    monkeypatch.setattr("retro_music_master.song.presets.PRESET_INDEX", index)
    assert load_presets("FM") == []
    for text in ("{", "[]", '{"tones": [{}]}', '{"tones": 1}'):
        index.write_text(text, encoding="utf-8")
        assert load_presets("FM") == []
