"""定番パターンのデータ、曲への置き方、コマンド、画面を確かめる。"""

import json
import os

import numpy as np
import pytest
from gui_helpers import wait

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QDialog

from retro_music_master.gui.editor import same_song
from retro_music_master.gui.patterns import PatternChoice, PatternDialog
from retro_music_master.issues import ContentError
from retro_music_master.output.midi import create_midi
from retro_music_master.song.document import new_song
from retro_music_master.song.folder import with_tone
from retro_music_master.song.operations import apply_operations
from retro_music_master.song.patterns import ROLES, SOURCES, load_patterns, place_pattern

PATTERNS = {source: load_patterns(source) for source in SOURCES}
ALL = [pattern for patterns, _ in PATTERNS.values() for pattern in patterns]
# 家庭用ゲーム機では、ノイズも三角波も 1 音ずつしか出せない
TRIANGLES = {"kick", "big_drum", "tom_low", "tom_high"}


def empty(pattern=None, **items):
    song = {**new_song("試験"), **items}
    if pattern:
        beats, unit = pattern.meter
        song["meters"] = [{"start": 0, "beats": beats, "unit": unit}]
    return song


def get(source, name):
    return next(item for item in PATTERNS[source][0] if item.id == name)


def put(song, pattern, *arguments, tones=None, **options):
    """パターンを加えた曲と、音色を返す。"""
    placed = place_pattern(song, tones or {}, pattern, *arguments, **options)
    tones = {**(tones or {}), **{tone.entry["id"]: tone for tone in placed.tones}}
    for tone in placed.tones:
        song = with_tone(song, tone)
    return apply_operations(song, placed.operations, tones).song, tones, placed


def refuse(song, pattern, *arguments, **options):
    with pytest.raises(ContentError) as error:
        put(song, pattern, *arguments, **options)
    return error.value.issues[0]


def test_same_patterns_for_every_source():
    assert all(not issues for _, issues in PATTERNS.values())
    names = [[pattern.id for pattern in patterns] for patterns, _ in PATTERNS.values()]
    assert names == [names[0]] * 3 and len(names[0]) == 18
    assert len(dict.fromkeys(pattern.genre for pattern in PATTERNS["FM"][0])) == 6


@pytest.mark.parametrize("pattern", ALL, ids=lambda item: f"{item.source}-{item.id}")
def test_pattern_fits_song_and_midi(pattern):
    song, tones, placed = put(empty(pattern), pattern, 1, pattern.bars * 2)
    notes = song["tracks"][0]["notes"]
    assert len(notes) == placed.count == len(pattern.notes) * 2
    # 後半は、前半と同じ
    first, second = notes[: len(notes) // 2], notes[len(notes) // 2 :]
    assert [note["start"] + pattern.length for note in first] == [note["start"] for note in second]
    # 音源の名前どおりの音色だけを使う
    engines = {tone.document["tone"]["source"] for tone in tones.values()}
    allowed = {"PSG": {"psg", "wavetable"}, "FM": {"opn", "psg"}, "PCM": {"pcm"}}
    assert engines <= allowed[pattern.source]
    if pattern.source == "FM":
        assert "opn" in engines
    create_midi(song, tones, [placed.track])


@pytest.mark.parametrize("pattern", PATTERNS["PSG"][0], ids=lambda item: item.id)
def test_psg_uses_one_voice_each(pattern):
    for group in (TRIANGLES, set(ROLES) - TRIANGLES):
        notes = [note for note in pattern.notes if note[2] in group]
        for before, after in zip(notes, notes[1:], strict=False):
            assert before[0] + before[1] <= after[0]


def test_bars_cut_pattern_in_the_middle():
    pattern = get("FM", "pop_8beat")
    song, _, placed = put(empty(), pattern, 3, 3)
    assert (placed.start, placed.end) == (3840, 9600)
    notes = song["tracks"][0]["notes"]
    assert min(note["start"] for note in notes) == 3840
    assert max(note["start"] + note["length"] for note in notes) <= 9600


def test_tones_are_shared_and_names_kept():
    pattern = get("FM", "pop_8beat")
    song, tones, first = put(empty(), pattern, 1, 1)
    song, tones, second = put(song, pattern, 2, 1, tones=tones)
    assert first.tones and not second.tones
    assert [track["id"] for track in song["tracks"]] == ["drum", "drum2"]
    # 同じ ID の別の音色は、変えずに残す
    entry = {"id": "melodic_tom", "file": "melodic_tom-00000000.rtone.json", "sha256": "0" * 64}
    song, _, _ = put(empty(tones=[entry]), pattern, 1, 1)
    assert song["tones"][0] == entry
    assert "melodic_tom_2" in [tone["id"] for tone in song["tones"]]


def test_place_that_does_not_fit_is_refused():
    pattern = get("PSG", "pop_8beat")
    waltz = empty(meters=[{"start": 0, "beats": 4, "unit": 4}, {"start": 3840, "beats": 3, "unit": 4}])
    issue = refuse(waltz, pattern, 2, 2)
    assert issue.code == "meter_mismatch" and issue.details["value"] == 3
    assert refuse(waltz, pattern, 5, 1).code == "meter_mismatch"
    put(waltz, pattern, 1, 2)
    assert refuse(empty(length=1920), pattern, 1, 2).code == "out_of_range"
    assert refuse(empty(), pattern, 0, 1).code == "out_of_range"
    assert refuse(empty(), pattern, 1, 1, track="none").code == "unknown_reference"


def test_existing_track_keeps_keys_and_notes():
    pattern, other = get("PSG", "pop_8beat"), get("PSG", "pop_dance")
    song, tones, _ = put(empty(), pattern, 1, 2)
    keys = song["tracks"][0]["keys"]
    assert refuse(song, pattern, 1, 1, tones=tones, track="drum").code == "note_overlap"
    changed, _, placed = put(song, other, 2, 1, tones=tones, track="drum", replace=True)
    track = changed["tracks"][0]
    assert [key for key in track["keys"] if key in keys] == keys
    assert "open_hat" in {ROLE[key["key"]] for key in track["keys"]}
    assert track["notes"][: len(track["notes"]) - placed.count] == [
        note for note in song["tracks"][0]["notes"] if note["start"] < 1920
    ]


ROLE = {key: role for role, (key, _) in ROLES.items()}


def test_psg_refuses_track_with_fm_tones():
    song, tones, _ = put(empty(), get("FM", "pop_8beat"), 1, 1)
    issue = refuse(song, get("PSG", "pop_8beat"), 2, 1, tones=tones, track="drum")
    assert issue.code == "source_mismatch" and "melodic_tom" in issue.message
    # FM では、PSG・SSG の音色も使える
    song, tones, _ = put(empty(), get("PSG", "pop_8beat"), 1, 1)
    put(song, get("FM", "pop_8beat"), 2, 1, tones=tones, track="drum")
    # PCM は、ほかの音源と混ぜない
    issue = refuse(song, get("PCM", "pop_8beat"), 2, 1, tones=tones, track="drum")
    assert issue.code == "source_mismatch"


# ---- データの読み込み ----

KICK = {"kick": {"tone": "PSG/023_triangle_kick", "pitch": 33, "volume": 1}}


def write(folder, name="90_mine.json", tones=KICK, **changes):
    item = {
        "id": "mine", "label": "自作", "description": "試験", "meter": [4, 4],
        "tempo": [90, 120], "bars": 1, "step": 480, "lanes": {"kick": "9- .5"},
    }  # fmt: skip
    document = {"genre": "自作", "tones": tones, "patterns": [{**item, **changes}]}
    (folder / "PSG").mkdir(exist_ok=True)
    (folder / "PSG" / name).write_text(json.dumps(document), encoding="utf-8")


def test_added_file_is_loaded(tmp_path):
    write(tmp_path)
    (pattern,), issues = load_patterns("PSG", tmp_path)
    assert not issues and pattern.genre == "自作"
    assert pattern.notes == ((0, 960, "kick", 127), (1440, 480, "kick", 71))


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"lanes": {"kick": "9..."}, "step": 240}, "4 区切り"),
        ({"lanes": {"kick": "x..."}}, "使える文字"),
        ({"lanes": {"kick": ".-.."}}, "続けて"),
        ({"lanes": {"kick": "...."}}, "音符がありません"),
        ({"lanes": {"drum": "9..."}}, "使えません"),
        ({"lanes": {"hat": "9..."}}, "音色がありません"),
        ({"meter": [4, 3]}, "分母"),
        ({"meter": 4}, "not iterable"),
        ({"id": "Mine"}, "英小文字"),
        ({"tones": {"kick": {**KICK["kick"], "tone": "FM/117_taiko"}}}, "PSG の音色"),
        ({"tones": {"kick": {**KICK["kick"], "tone": "PSG/999_none"}}}, "がありません"),
        ({"tones": {"kick": {**KICK["kick"], "tone": "PSG/../FM/117_taiko"}}}, "使えません"),
        ({"tones": {"kick": {"tone": "PSG/023_triangle_kick", "pitch": 33}}}, "volume がありません"),
    ],
)
def test_broken_file_is_skipped_with_reason(tmp_path, changes, reason):
    write(tmp_path, "10_good.json", id="good")
    write(tmp_path, **changes)
    patterns, (issue,) = load_patterns("PSG", tmp_path)
    assert [pattern.id for pattern in patterns] == ["good"]
    assert "90_mine.json" in issue.message and reason in issue.message


def test_repeated_id_and_invalid_json_are_skipped(tmp_path):
    write(tmp_path, "10_good.json")
    write(tmp_path)
    (tmp_path / "PSG" / "95_text.json").write_text("{", encoding="utf-8")
    patterns, issues = load_patterns("PSG", tmp_path)
    assert len(patterns) == 1 and len(issues) == 2
    assert load_patterns("FM", tmp_path) == ([], [])


# ---- コマンド ----


def test_command_adds_pattern(run):
    code, document = run("info", "patterns")
    listed = document["result"]["sources"]["PSG"]["patterns"]
    assert code == 0 and listed[0]["id"] == "pop_8beat"
    run("create", "a/a.rmm.json")
    command = ("add-pattern", "a/a.rmm.json", "--revision", "1", "--source", "PSG",
               "--pattern", "pop_8beat", "--bar", "1", "--bars", "4")  # fmt: skip
    assert run(*command, "--dry-run")[1]["result"]["saved"] is False
    code, document = run(*command)
    result = document["result"]
    assert (code, result["track"], result["revision"]) == (0, "drum", 2)
    assert result["range_at"] == ["1:1", "5:1"] and "triangle_kick" in result["tones"]
    code, document = run("check", "a/a.rmm.json")
    assert document["result"]["note_count"] == result["note_count"] and not document["warnings"]


def test_command_reports_mistakes(run):
    run("create", "a/a.rmm.json")
    base = ("add-pattern", "a/a.rmm.json", "--revision", "1", "--bar", "1", "--bars", "1")
    code, document = run(*base, "--source", "PSG", "--pattern", "pop_8bea")
    assert code == 1 and document["errors"][0]["code"] == "unknown_reference"
    assert run(*base, "--source", "SAMPLE", "--pattern", "pop_8beat")[0] == 2
    assert run(*base, "--source", "FM", "--pattern", "pop_8beat", "--replace")[0] == 2


# ---- 画面 ----


def test_dialog_adds_in_one_step(window, monkeypatch):
    before = window._session.editor.song
    chosen = []

    def run_dialog(dialog):
        chosen.append(dialog.choice())
        dialog.source.setCurrentIndex(dialog.source.findData("FM"))
        dialog.genre.setCurrentText("ロック")
        dialog.pattern.setCurrentIndex(dialog.pattern.findData("rock_drive"))
        dialog.bar.setValue(1)
        dialog.bars.setValue(2)
        dialog.done(QDialog.DialogCode.Accepted)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(PatternDialog, "exec", run_dialog)
    window._tracks.add_pattern()
    track = window._state.track
    assert track["name"] == "ドラム（疾走）" and track["type"] == "drum"
    window._tracks.add_pattern()
    # 前回の選択を引き継ぐ
    assert chosen[1] == PatternChoice("FM", "rock_drive", 2)
    window._session.undo()
    window._session.undo()
    assert same_song(window._session.editor.song, before)


def test_dialog_keeps_pattern_between_sources(window):
    dialog = PatternDialog(window, window._state, PatternChoice("PSG", "latin_samba"))
    assert dialog.genre.currentText() == "ラテン"
    dialog.source.setCurrentIndex(dialog.source.findData("FM"))
    assert dialog.pattern.currentData() == "latin_samba"
    assert dialog.place().tones
    dialog.genre.setCurrentText("ジャズ")
    assert dialog.pattern.currentData() == "jazz_swing"


def test_dialog_explains_why_it_cannot_add(window):
    dialog = PatternDialog(window, window._state, PatternChoice("PSG", "classic_waltz"))
    assert dialog.place() is None and not dialog._ok.isEnabled()
    assert "3/4 拍子" in dialog._problem.text()
    dialog.pattern.setCurrentIndex(dialog.pattern.findData("classic_march"))
    assert dialog._problem.text() == "" and dialog._ok.isEnabled()


def test_preview_does_not_change_song(window):
    before, request = window._session.editor.song, window._engine._request
    dialog = PatternDialog(window, window._state, PatternChoice("FM", "pop_8beat", 2, alone=True))
    dialog.bar.setValue(2)
    dialog._preview()
    song = window._engine._request.song
    assert len(song["tracks"]) == len(before["tracks"]) + 1
    placed = dialog.place()
    assert window._engine._request.span == (placed.start, placed.end)
    assert window._engine._mask == (frozenset(), frozenset({placed.track}))
    dialog.reject()
    assert window._session.editor.song is before
    assert window._engine._request.song is request.song and window._engine._request.span is None
    assert window._engine._mask == (frozenset(), frozenset())


def test_preview_plays_range_and_stops_on_close(window, monkeypatch):
    monkeypatch.setattr(window, "_open_device", lambda: True)
    monkeypatch.setattr(window._device, "poll", lambda: True)
    dialog = PatternDialog(window, window._state, PatternChoice("PSG", "pop_8beat", 1, alone=True))
    dialog.bar.setValue(2)
    dialog._play.click()
    assert window._engine.status().playing

    def heard():
        return np.abs(window._engine.fill(1024)).max() > 0

    wait(heard)
    placed = dialog.place()
    assert placed.start <= window._engine.status().tick < placed.end
    # 再生したまま、型と音源を替えられる
    dialog.source.setCurrentIndex(dialog.source.findData("FM"))
    dialog._preview()
    wait(lambda: window._engine._built is window._engine._request)
    wait(heard)
    # 止めると「再開」になり、続きから鳴らせる
    assert dialog._play.text() == "■ 停止"
    dialog._play.click()
    assert dialog._play.text() == "▶ 再開"
    window._engine.fill(1024)
    place = window._engine.status().tick
    dialog._play.click()
    assert dialog._play.text() == "■ 停止" and window._engine.status().tick >= place > placed.start
    dialog.reject()
    window._engine.fill(1024)
    wait(lambda: window._engine.fill(1024) is not None and not window._engine.status().playing)


def test_dialog_extends_the_fixed_end(window):
    """曲末を指定した曲でも、超える範囲に加えられ、1 回で元に戻せる。"""
    state = window._state
    end = state.end
    assert state.apply([{"op": "set", "path": "length", "value": end}])
    before = state.song
    dialog = PatternDialog(window, state, PatternChoice("PSG", "pop_8beat", 2))
    dialog.bar.setValue(state.meters.locate(end)[0])
    placed = dialog.place()
    assert placed.end > end and state.apply(placed.operations, placed.tones)
    assert state.song["length"] == placed.end
    window._session.undo()
    assert same_song(state.song, before)
