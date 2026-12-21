"""コマンドの共通の動作を確かめる。"""

import pytest

from retro_music_master.cli import main as cli
from retro_music_master.issues import (
    ContentError,
    FileError,
    Issue,
    LibraryError,
    RevisionError,
)


def test_version(run):
    code, document = run("--version")
    assert code == 0
    assert set(document["result"]) == {"version", "engine_version", "python_version"}
    assert document["result"]["engine_version"] == "0.3.0"
    assert document["warnings"] == []


@pytest.mark.parametrize("option", ["-h", "--help"])
def test_help(run, option):
    code, document = run(option)
    assert code == 0
    assert "--version" in document["result"]["help"]


@pytest.mark.parametrize("arguments", [[], ["--unknown"], ["unknown"], ["--vers"]])
def test_invalid_arguments(run, arguments):
    code, document = run(*arguments)
    assert code == 2
    assert document["errors"][0]["code"] == "invalid_argument"


@pytest.mark.parametrize(
    ("error", "expected"),
    [(ContentError, 1), (FileError, 3), (LibraryError, 4), (RevisionError, 6)],
)
def test_exit_codes(run, monkeypatch, error, expected):
    def fail(_):
        raise error([Issue("sample", "試験用の誤り", {"path": "n1"})])

    monkeypatch.setattr(cli, "_run", fail)
    code, document = run()
    assert code == expected
    assert document["errors"] == [{"code": "sample", "path": "n1", "message": "試験用の誤り"}]


def test_many_errors_are_shortened(run, monkeypatch):
    def fail(_):
        raise ContentError([Issue("sample", "試験用の誤り")] * 60)

    monkeypatch.setattr(cli, "_run", fail)
    document = run()[1]
    assert (len(document["errors"]), document["omitted_errors"]) == (50, 10)


def test_internal_error_keeps_json_output(run, monkeypatch):
    def fail(_):
        raise RuntimeError("想定外")

    monkeypatch.setattr(cli, "_run", fail)
    code, document = run()
    assert code == 5
    assert document["errors"][0]["code"] == "internal_error"
