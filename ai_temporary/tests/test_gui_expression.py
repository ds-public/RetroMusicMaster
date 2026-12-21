"""第 2 版の表現を、画面だけで編集できることを確かめる。"""

import os

import numpy as np
import pytest
from gui_helpers import LEFT, NONE, wait

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog

from retro_music_master.gui.dialogs import ExpressionDialog, SongDialog
from retro_music_master.gui.lanes import LANES
from retro_music_master.song.fields import NOTE_FIELDS, PHRASE_FIELDS, SONG_FIELDS, TRACK_FIELDS
from retro_music_master.song.operations import apply_operations

ACCEPTED, REJECTED = QDialog.DialogCode.Accepted, QDialog.DialogCode.Rejected


def apply(window, *items):
    assert window.edit([{"op": "set", "path": path, "value": value} for path, value in items])


def kinds(window):
    box = window._roll.kinds
    return {box.itemData(n): box.itemText(n) for n in range(box.count())}


def choose(window, name):
    window._roll.kinds.setCurrentIndex(window._roll.kinds.findData(name))
    assert window._roll.changes.kind == name


def source(window):
    return window._state.tone.document["tone"]["source"]


def test_only_usable_curves_are_offered(window):
    state = window._state
    common = {"velocity", "volume_curve", "pan_curve"}
    pitched = common | {"pitch_curve", "vibrato_curve"}
    timbres = {
        "psg": {"duty_curve", "noise_rate_curve"},
        "opn": {"modulation_curve", "feedback_curve"},
        "dx7": {"modulation_curve", "feedback_curve"},
        "wavetable": set(),
    }
    seen = set()
    for track in state.song["tracks"]:
        state.select_track(track["id"])
        expected = common if track["type"] == "drum" else pitched | timbres[source(window)]
        assert set(kinds(window)) == expected
        seen.add(track["type"])
    assert seen == {"tone", "drum"}


def test_every_lane_can_be_edited(window):
    """使えるすべての曲線で、点の追加、数値での変更、削除ができる。"""
    state, changes, values = window._state, window._roll.changes, window._values
    for track in state.song["tracks"]:
        state.select_track(track["id"])
        for name in kinds(window):
            if name == "velocity":
                continue
            choose(window, name)
            changes.set_points([], None)
            place = QPoint(round(window._roll.view.x(480)), changes.height() // 3)
            QTest.mouseDClick(changes, LEFT, NONE, place)
            assert len(changes.points) == 1
            for value in (LANES[name].low, LANES[name].high):
                values.value.setValue(value)
                assert state.track[name][0][1] == pytest.approx(value)
                assert not window.grab().isNull()
            QTest.keyClick(window, Qt.Key.Key_Delete)
            assert state.track[name] == []


def test_tone_value_is_the_starting_point(window):
    state, changes = window._state, window._roll.changes
    assert source(window) == "psg"
    choose(window, "duty_curve")
    value = state.tone.document["tone"]["duty"]
    assert changes.neutral == value
    changes.add_point_at(960)
    assert changes.points == [[960, value, "linear"]]


def test_unusable_curve_is_marked_and_removable(window):
    state = window._state
    name = state.track["id"]
    other = next(
        track["tone"] for track in state.song["tracks"]
        if track["type"] == "tone" and state.content.tones[track["tone"]].document["tone"]["source"] != "psg"
    )  # fmt: skip
    choose(window, "duty_curve")
    apply(window, (f"{name}.duty_curve", [[0, 25]]), (f"{name}.tone", other))
    assert kinds(window)["duty_curve"].startswith("⚠")
    assert window._roll.changes.kind == "duty_curve" and not window._roll.changes.usable
    assert not window.grab().isNull()
    window._roll.changes.set_points([], None)
    # 点がなくなると選択肢から外れ、強さの表示に戻る
    assert "duty_curve" not in kinds(window) and window._roll.changes.kind == "velocity"


def mono_notes(window):
    """最初のトラックに、隣り合う3つの音符だけを置く。"""
    name = window._state.track["id"]
    apply(window, (f"{name}.mode", "mono"), ("loop_start", 0))
    identifiers = [note["id"] for note in window._state.track["notes"]]
    notes = [{"start": n * 480, "length": 480, "pitch": 72 + 5 * n} for n in range(3)]
    assert window.edit(
        [{"op": "remove_notes", "ids": identifiers}, {"op": "add_notes", "track": name, "notes": notes}]
    )
    return [note["id"] for note in window._state.track["notes"]]


def test_edit_phrase_of_one_note(window):
    state, fields = window._state, window._values.phrase
    _, second, _ = mono_notes(window)
    state.select({second})
    fields.glide.setValue(60)
    fields.legato.click()
    fields.source.setFocus()
    QTest.keyClicks(fields.source, "C4")
    QTest.keyClick(fields.source, Qt.Key.Key_Return)
    assert {key: state.note[key] for key in PHRASE_FIELDS} == {"glide": 60, "glide_from": 60, "legato": True}
    assert fields.source.text() == "C4" and fields.legato.isChecked() and not fields.problem.text()
    # 空にすると、前の音の高さに戻る
    fields.source.setFocus()
    fields.source.selectAll()
    QTest.keyClick(fields.source, Qt.Key.Key_Backspace)
    QTest.keyClick(fields.source, Qt.Key.Key_Return)
    assert "glide_from" not in state.note
    fields.legato.click()
    fields.glide.setValue(0)
    assert not set(state.note) & set(PHRASE_FIELDS)


def test_edit_phrase_of_several_notes(window):
    state, fields = window._state, window._values.phrases
    names = mono_notes(window)
    state.select({names[1]})
    window._values.phrase.glide.setValue(30)
    state.select(names)
    assert fields.glide.text() == "さまざま"
    before = state.song
    fields.glide.editingFinished.emit()
    assert state.song is before
    fields.glide.setValue(90)
    fields.legato.click()
    assert all(note["glide"] == 90 and note["legato"] for note in state.track["notes"])
    window._session.undo()
    assert not any(note.get("legato") for note in state.track["notes"])


def test_ignored_phrase_shows_the_reason(window):
    state, fields = window._state, window._values.phrase
    first, second, _ = mono_notes(window)
    name = state.track["id"]
    state.select({first})
    fields.legato.click()
    assert "ループ開始点" in fields.problem.text()
    state.select({second})
    fields.legato.click()
    fields.glide.setValue(60)
    assert not fields.problem.text()
    apply(window, (f"{second}.length", 240), (f"{second}.start", 600))
    assert "つながりません" in fields.problem.text()
    apply(window, (f"{name}.mode", "poly"))
    assert "滑り始める高さ" in fields.problem.text()
    marks = state.marks
    assert marks[second].glide_problem and marks[second].legato_problem
    drum = next(track["id"] for track in state.song["tracks"] if track["type"] == "drum")
    state.select_track(drum)
    state.select({state.track["notes"][0]["id"]})
    assert fields.isHidden()


def test_marks_are_drawn(window):
    state, notes = window._state, window._roll.notes
    _, second, _ = mono_notes(window)

    def picture():
        image = notes.grab().toImage()
        return np.frombuffer(image.constBits(), np.uint8).copy()

    plain = picture()
    apply(window, (f"{second}.glide", 120))
    slide = picture()
    apply(window, (f"{second}.legato", True))
    joined = picture()
    assert (plain != slide).any() and (slide != joined).any()


def test_fields_fit_the_window(window):
    """表示倍率が 150% の標準の窓でも、数値欄が収まることを確かめる。"""
    assert window._values.minimumSizeHint().width() <= 1040


def loaded(window):
    return window._engine._request.song


def test_expression_dialog_previews_and_commits(window, monkeypatch):
    state = window._state
    before = state.song
    results = iter((REJECTED, ACCEPTED))

    def run(dialog):
        dialog.fields["reverb"].setValue(0.4)
        dialog.fields["vibrato_rate"].setValue(6)
        wait(lambda: loaded(window)["tracks"][0]["reverb"] == 0.4)
        # 確定するまで、曲は変わらない
        assert state.song is before
        result = next(results)
        dialog.done(result)
        return result

    monkeypatch.setattr(ExpressionDialog, "exec", run)
    window._tracks.edit_expression()
    assert state.song is before and loaded(window) is before
    window._tracks.edit_expression()
    assert (state.track["reverb"], state.track["vibrato_rate"]) == (0.4, 6)
    assert loaded(window) is state.song
    # まとめて1回で取り消せる
    window._session.undo()
    assert state.track["reverb"] == 0 and state.track["vibrato_rate"] == before["tracks"][0]["vibrato_rate"]


def test_drum_expression_has_only_effects(window):
    state = window._state
    drum = next(track for track in state.song["tracks"] if track["type"] == "drum")
    assert set(ExpressionDialog(window, state, drum).fields) == {"echo", "reverb", "chorus"}
    assert ExpressionDialog(window, state, drum).operations() == []


def test_song_dialog_effects(window, monkeypatch):
    state = window._state

    def run(dialog):
        dialog.effects["echo_settings.time"].setValue(3840)
        dialog.effects["echo_settings.repeats"].setValue(16)
        wait(lambda: "エコーの長さ" in dialog._problem.text())
        dialog.effects["echo_settings.time"].setValue(240)
        dialog.effects["echo_settings.repeats"].setValue(3)
        dialog.effects["reverb_settings.time"].setValue(2.5)
        wait(lambda: loaded(window)["reverb_settings"]["time"] == 2.5 and not dialog._problem.text())
        # 試聴のボタンで、開いたまま再生できる
        dialog._play.click()
        assert window._engine.status().playing and "停止" in dialog._play.text()
        dialog._play.click()
        dialog.done(ACCEPTED)
        return ACCEPTED

    monkeypatch.setattr(SongDialog, "exec", run)
    window.edit_song()
    assert state.song["echo_settings"] == {"time": 240, "feedback": 0.6, "repeats": 3}
    assert state.song["reverb_settings"] == {"time": 2.5, "brightness": 0.5}


def test_every_field_can_be_edited_on_the_screen(window):
    """追加したすべての項目に、画面の欄があることを確かめる。"""
    state = window._state
    song, expression = SongDialog(window, state), ExpressionDialog(window, state, state.track)
    settings = {
        f"{name}.{item}" for name, group in SONG_FIELDS.items() if name.endswith("_settings")
        for item in group.fields
    }  # fmt: skip
    assert set(song.effects) == settings
    table = {"id", "name", "memo", "type", "tone", "mode", "midi_program", "volume", "pan"}
    assert set(TRACK_FIELDS["tone"]) == table | set(expression.fields) | (set(LANES) - {"velocity"})
    assert set(PHRASE_FIELDS) | set(NOTE_FIELDS) == {
        "start", "length", "pitch", "velocity", "glide", "glide_from", "legato",
    }  # fmt: skip


def test_editing_matches_the_commands(window):
    """画面で変えた曲が、同じ操作をコマンドで行った結果と一致する。"""
    state = window._state
    before = state.song
    name = state.track["id"]
    choose(window, "pan_curve")
    window._roll.changes.set_points([[0, -0.5, "linear"], [960, 0.5, "linear"]], None)
    operation = {"op": "set", "path": f"{name}.pan_curve", "value": [[0, -0.5], [960, 0.5]]}
    expected = apply_operations(before, [operation], state.content.tones).song
    assert state.song["tracks"] == expected["tracks"]
