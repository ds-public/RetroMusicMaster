"""ヘルプのメニュー、ソフトウェアの情報、付属のページを確かめる。"""

import json
import re
import tomllib
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import unquote

import pytest
from PySide6.QtWidgets import QLabel, QPlainTextEdit

from retro_music_master import __version__
from retro_music_master.gui import help as help_module
from retro_music_master.gui.help import AboutDialog, LicenseDialog
from retro_music_master.software import INFORMATION_FILE, ROOT, load_software, read_version

SOFTWARE = load_software()
PAGES = [*sorted((ROOT / "Manual").glob("*.html")), SOFTWARE.release_note]


class Page(HTMLParser):
    """リンク先と、見出しなどの id を集める。"""

    def __init__(self, path):
        super().__init__()
        self.links, self.ids, self.sounds = [], set(), []
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attributes):
        values = dict(attributes)
        self.links += [values[key] for key in ("href", "src") if key in values]
        self.ids.add(values.get("id"))
        if tag == "audio":
            self.sounds.append(values["src"])


def test_menu(window, monkeypatch):
    menu = window.menuBar().actions()[-1].menu()
    assert menu.title() == "ヘルプ"
    names = ["このソフトウェアについて", "", "マニュアル", "リリースノート"]
    assert [action.text() for action in menu.actions()] == names
    about, _, manual, note = menu.actions()
    shown, opened = [], []
    monkeypatch.setattr(AboutDialog, "exec", lambda dialog: shown.append(dialog))
    monkeypatch.setattr(
        help_module.QDesktopServices, "openUrl", lambda url: opened.append(url) or True
    )
    about.trigger()
    assert len(shown) == 1
    manual.trigger()
    note.trigger()
    # 既定のブラウザに渡す
    assert [url.toLocalFile() for url in opened] == [
        SOFTWARE.manual.as_posix(), SOFTWARE.release_note.as_posix()
    ]  # fmt: skip


def test_failure_is_reported(window, monkeypatch):
    monkeypatch.setattr(help_module.QDesktopServices, "openUrl", lambda url: False)
    window.menuBar().actions()[-1].menu().actions()[2].trigger()
    assert "マニュアルを開けません" in window._notice.text()


def test_broken_information_is_reported(window, monkeypatch, tmp_path):
    path = tmp_path / "SoftwareInfo.json"
    monkeypatch.setattr(load_software, "__defaults__", (path,))
    for content in (None, "{", "[]", "{}", '{"name": 1}'):
        if content is not None:
            path.write_text(content, encoding="utf-8")
        for action in window.menuBar().actions()[-1].menu().actions():
            window._notice.setText("")
            if action.text():
                action.trigger()
                assert "SoftwareInfo.json" in window._notice.text()
        assert read_version() == "不明"


def test_about(window):
    texts = [label.text() for label in AboutDialog(window, SOFTWARE).findChildren(QLabel)]
    for text in ("Retro Music Master", f"Version {__version__}", "DS-Works", "MIT"):
        assert text in texts


def test_licenses(window):
    dialog = LicenseDialog(window, SOFTWARE)
    assert [dialog.tabs.tabText(index) for index in range(dialog.tabs.count())] == [
        "日本語", "English"
    ]  # fmt: skip
    japanese, english = (
        dialog.tabs.widget(index).toPlainText() for index in range(dialog.tabs.count())
    )
    assert isinstance(dialog.tabs.widget(0), QPlainTextEdit)
    assert "無償で許可" in japanese and "Permission is hereby granted" in english
    assert all("Copyright (c) 2026 DS-Works" in text for text in (japanese, english))


def test_version_is_the_same_everywhere():
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)
    assert json.loads(INFORMATION_FILE.read_text(encoding="utf-8"))["version"] == __version__
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["version"] == __version__
    # 版を上げたときに、リリースノートの書き忘れを見つける
    versions = re.findall(
        r"<h2[^>]*>Version ([^<]+)</h2>", SOFTWARE.release_note.read_text(encoding="utf-8")
    )
    assert versions[0] == __version__


def test_release_note_is_newest_first():
    text = SOFTWARE.release_note.read_text(encoding="utf-8")
    dates = re.findall(r"<time[^>]*>([^<]+)</time>", text)
    moments = [datetime.strptime(date, "%Y/%m/%d %H:%M") for date in dates]
    assert moments and moments == sorted(moments, reverse=True)


@pytest.mark.parametrize("path", PAGES, ids=lambda path: path.name)
def test_links_reach_their_targets(path):
    page = Page(path)
    for link in page.links:
        if link.startswith("https://"):
            continue
        file, _, anchor = unquote(link).partition("#")
        target = path.parent / file if file else path
        assert target.is_file(), link
        assert not anchor or anchor in Page(target).ids, link


def test_every_sample_can_be_played():
    folder = ROOT / "Samples"
    page = Page(ROOT / "Manual" / "samples.html")
    played = {(ROOT / "Manual" / sound).resolve() for sound in page.sounds}
    assert played == set(folder.glob("*/output/*.ogg"))
    documents = [path.name.split(".")[0] for path in folder.glob("*/*.rmm.json")]
    assert sorted(path.stem for path in played) == sorted(documents)
