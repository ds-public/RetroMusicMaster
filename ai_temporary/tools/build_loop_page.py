"""ループする曲を WAV と Ogg にし、ブラウザで継ぎ目を確かめるページを1つの HTML にまとめる。

使い方: .venv\\Scripts\\python.exe ai_temporary\\tools\\build_loop_page.py 曲.rmm.json ページ.html
"""

import argparse
import base64
import html
import json
import sys
import tempfile
from pathlib import Path

from retro_music_master.issues import IssueError
from retro_music_master.output.audio import Recording, save_ogg, save_wav
from retro_music_master.output.ogg import DEFAULT_QUALITY
from retro_music_master.song.folder import load_song, load_tones

_TEMPLATE = Path(__file__).resolve().with_name("loop_page.html")


def build(song_path: Path) -> str:
    song = load_song(song_path)
    tones, _ = load_tones(song_path, song)
    files = {}
    with tempfile.TemporaryDirectory() as folder:
        for name in ("wav", "ogg"):
            path = Path(folder) / f"loop.{name}"
            recording = Recording(song, tones)
            if recording.loop is None:
                raise ValueError("ループのない曲は確かめられません。")
            if name == "wav":
                save_wav(path, recording, overwrite=False)
            else:
                save_ogg(path, recording, DEFAULT_QUALITY, overwrite=False, dry_run=False)
            files[name] = base64.b64encode(path.read_bytes()).decode("ascii")
    expected = {
        "rate": recording.sample_rate,
        "length": recording.length,
        "start": recording.loop.start,
        "loopLength": recording.loop.length,
    }
    # スクリプトの中に文字列をそのまま置けるよう、タグの始まりを打ち消す
    data = json.dumps({"expected": expected, "files": files}).replace("<", "\\u003c")
    page = _TEMPLATE.read_text(encoding="utf-8")
    return page.replace("{{name}}", html.escape(song["name"])).replace("{{data}}", data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("song", type=Path, metavar="曲")
    parser.add_argument("output", type=Path, metavar="ページ")
    options = parser.parse_args()
    try:
        page = build(options.song)
        options.output.write_text(page, encoding="utf-8", newline="\n")
    except (IssueError, OSError, ValueError) as error:
        print(f"エラー: {error}")
        return 1
    print(f"作成しました: {options.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
