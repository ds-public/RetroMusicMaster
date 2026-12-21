"""PCM のプリセット音色を、計算だけで作って preset_tones へ書き出す。

RetroSoundMaster の仮想環境で実行する。録音した素材は使わない。

    ../RetroSoundMaster/.venv/Scripts/python.exe ai_temporary/tools/pcm_presets/make.py
"""

import contextlib
import io
import json
import sys
import wave
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE), str(ROOT / "src"), str(ROOT.parent / "RetroSoundMaster" / "src")]

import percussion  # noqa: E402, F401  打楽器の音色を登録する
from instruments import SOUNDS  # noqa: E402
from labels import ADDED, DESCRIPTIONS  # noqa: E402
from waves import finish, keeps_time  # noqa: E402

PRESETS = ROOT / "preset_tones"
SOURCE = PRESETS / "PCM.rsm.json"
WORK = ROOT / "ai_temporary" / "work" / "pcm"
# ほかのプリセット音色と揃える音量（dB）
TARGET = -15.05
MEMO = "PCM のプリセット音色の編集元。s1 の音色を選び替えて試聴する。音色は preset_tones/PCM/ へ書き出して使う"


def rsm(*arguments):
    from retro_sound_master.cli.main import main

    output = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    with contextlib.redirect_stdout(output):
        code = main([str(value) for value in arguments])
    output.flush()
    text = output.buffer.getvalue().decode("utf-8")
    if code:
        raise SystemExit(f"rsm {arguments[0]}: {text}")
    return json.loads(text)


def save_json(path, document):
    text = json.dumps(document, ensure_ascii=False, indent="\t") + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def create_wave(number):
    """素材を WAV に書き、元の高さとループの範囲（秒）を返す。"""
    material = finish(SOUNDS[number][0]())
    with wave.open(str(WORK / f"{number:03d}.wav"), "wb") as file:
        file.setparams((1, 2, material.rate, 0, "NONE", ""))
        file.writeframes(np.round(material.samples * 32767).astype("<i2").tobytes())
    loop = material.loop
    if loop:
        if not all(keeps_time(place, material.rate) for place in loop):
            raise ValueError(f"{number}: ループの範囲が標本に合いません")
        loop = {key: round(value / material.rate, 4) for key, value in zip(("start", "end"), loop, strict=True)}
    return material.root, loop


def read_index():
    return json.loads((PRESETS / "preset_tones.json").read_text(encoding="utf-8"))


def describe(items):
    """番号ごとの、ID、名前、分類、説明、タグを返す。"""
    entries = {}
    for item in items:
        if item["file"].startswith("FM/"):
            entries[item["number"]] = [item["name"][4:], item["label"], item["category"], item["description"], item["tags"]]
    for number, (name, label, category, description, tags) in ADDED.items():
        entries[number] = [name, label, category, description, tags.split(",")]
    for number, description in DESCRIPTIONS.items():
        entries[number][3] = description
    return {number: entries[number] for number in sorted(SOUNDS)}


def make():
    from retro_music_master.song.folder import import_tone
    from retro_music_master.synthesis.analysis import tone_level

    document = read_index()
    others = [item for item in document["tones"] if not item["file"].startswith("PCM/")]
    entries = describe(others)
    names = {number: f"{number:03d}_pcm_{entry[0]}" for number, entry in entries.items()}
    with ProcessPoolExecutor(8) as pool:
        materials = dict(zip(names, pool.map(create_wave, names), strict=True))

    rsm("create", SOURCE, "--force", "--input", save_json(WORK / "new.json", {"format": "retro_sound_master", "version": 1, "duration": 2, "memo": MEMO, "tones": {}, "channels": []}))
    for number, name in names.items():
        rsm("import-sample", SOURCE, "--tone", name, "--input", WORK / f"{number:03d}.wav")
    operations = []
    for number, name in names.items():
        root, loop = materials[number]
        _, envelope, options = SOUNDS[number]
        values = {
            "envelope": dict(zip(("attack", "decay", "sustain", "release"), envelope, strict=True)),
            "root_pitch": round(root, 3),
            "memo": f"{number:03d} {entries[number][1]}。{entries[number][3]}",
            **options,
        }
        if loop:
            values["loop"] = loop
        operations += [{"op": "set", "path": f"tones.{name}.{key}", "value": value} for key, value in values.items()]
    segment = {"tone": names[1], "start": 0, "length": 1, "pitch": "C4"}
    operations.append({"op": "add_channel", "channel": {"id": "c1", "segments": [{"id": "s1", **segment}]}})
    rsm("edit", SOURCE, "--operations", save_json(WORK / "edit.json", {"operations": operations}))

    folder = PRESETS / "PCM"
    folder.mkdir(exist_ok=True)

    def export():
        levels = {}
        for number, name in names.items():
            path = folder / f"{name}.rtone.json"
            rsm("export-tone", SOURCE, "--tone", name, "--output", path, "--force")
            levels[number] = tone_level(import_tone(f"pcm_{entries[number][0]}", path))
        return levels

    # 音量は値の 2 乗が振幅になる
    volumes = [
        {"op": "set", "path": f"tones.{names[number]}.volume", "value": round(min(1, 10 ** ((TARGET - level) / 40)), 3)}
        for number, level in export().items()
    ]
    rsm("edit", SOURCE, "--operations", save_json(WORK / "volume.json", {"operations": volumes}))
    levels = export()

    lines = []
    for number, (_, label, category, description, tags) in entries.items():
        file = f"PCM/{names[number]}.rtone.json"
        tone = json.loads((PRESETS / file).read_text(encoding="utf-8"))
        lines.append({
            "number": number, "name": names[number], "label": label, "file": file, "source": "pcm",
            "category": category, "description": description, "tags": [*tags, "16ビット"],
            "pitch_mode": tone["pitch_mode"], "level_db": round(levels[number], 1),
            "edit_source": "preset_tones/PCM.rsm.json",
        })  # fmt: skip
    rows = ",\n".join("\t\t" + json.dumps(item, ensure_ascii=False) for item in others + lines)
    text = '{\n\t"format": "preset_tones",\n\t"version": 1,\n\t"tones": [\n' + rows + "\n\t]\n}\n"
    (PRESETS / "preset_tones.json").write_text(text, encoding="utf-8", newline="\n")
    print(len(lines), "tones")


if __name__ == "__main__":
    WORK.mkdir(parents=True, exist_ok=True)
    rsm("work", "begin", "PCM のプリセット音色を作っています")
    try:
        make()
    finally:
        rsm("work", "end")
