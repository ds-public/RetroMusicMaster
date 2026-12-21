"""音声の書き出し。範囲とループの決め方は documents/08-AudioOutput.md に示す。"""

import math
import struct
import wave
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

import numpy as np
from numpy.typing import NDArray

from retro_music_master.issues import ContentError, Issue
from retro_music_master.output import ogg
from retro_music_master.output.ogg_library import load_library
from retro_music_master.song.document import Song
from retro_music_master.song.folder import Tone
from retro_music_master.storage import check_destination, file_error, save, save_stream
from retro_music_master.synthesis.mixer import Mixer, clipping_warnings, safe_volume
from retro_music_master.synthesis.synthesizer import Synthesizer

SAMPLE_RATES = (22050, 44100, 48000)
DEFAULT_RATE = 44100
MAXIMUM_LOOPS = 10
MAXIMUM_FADE = 30
DEFAULT_FADE = 5
MAXIMUM_PREVIEW_SECONDS = 60 * 60

# ループの終わりが欠けないように加える余白（秒）
_MARGIN = 0.1
_BLOCK = 65536
_CHANNELS = 2
_WIDTH = 2


@dataclass(frozen=True)
class Preview:
    """鑑賞用の書き出しの指定。"""

    loops: int
    fade: float = DEFAULT_FADE


@dataclass(frozen=True)
class Loop:
    """ファイルに記録するループ。単位は標本とする。"""

    start: int
    length: int


class Recording:
    """書き出す音声。blocks を最後まで読むと、最大振幅と警告が決まる。"""

    def __init__(
        self,
        song: Song,
        tones: Mapping[str, Tone],
        sample_rate: int = DEFAULT_RATE,
        preview: Preview | None = None,
        tracks: Collection[str] | None = None,
    ) -> None:
        if preview and song["loop_start"] is None:
            message = "ループのない曲は、鑑賞用に書き出せません。"
            raise ContentError([Issue("out_of_range", message, {"path": "loop_start"})])
        self.sample_rate = sample_rate
        self.peak = 0.0
        # 圧縮した音を復号したときの最大振幅。WAV では 0 のままとする
        self.encoded_peak = 0.0
        self.loop: Loop | None = None
        # 書き出した割合を受け取る関数。ここで例外を送出すると、保存せずに中止する
        self.progress: Callable[[float], None] | None = None
        self._volume = song["volume"]
        self._tracks = tracks
        self._fade_start: int | None = None
        self._fade_length = round(preview.fade * sample_rate) if preview else 0
        passes = preview.loops if preview and not self._fade_length else None
        self._mixer = Mixer(song, tones, Synthesizer(sample_rate), passes)
        timeline = self._mixer.timeline
        if timeline.passes is not None:
            self.length = timeline.total()
        elif preview:
            self._fade_start = timeline.loop_start + preview.loops * timeline.loop_length
            self.length = self._fade_start + self._fade_length
        else:
            shift = timeline.loop_shift()
            self.loop = Loop(timeline.loop_start + shift, timeline.loop_length)
            self.length = timeline.end + shift + round(_MARGIN * sample_rate)
        if preview and self.length > MAXIMUM_PREVIEW_SECONDS * sample_rate:
            message = (
                f"鑑賞用の長さは {MAXIMUM_PREVIEW_SECONDS // 60} 分までです"
                f"（現在は {self.duration / 60:.1f} 分）。ループの回数を減らしてください。"
            )
            details = {"value": round(self.duration, 1), "allowed": [0, MAXIMUM_PREVIEW_SECONDS]}
            raise ContentError([Issue("out_of_range", message, {"path": "loops", **details})])

    @property
    def duration(self) -> float:
        return self.length / self.sample_rate

    @property
    def clipping(self) -> bool:
        return self.final_peak > 1

    @property
    def safe_volume(self) -> float | None:
        return safe_volume(self._volume, self.final_peak)

    @property
    def final_peak(self) -> float:
        return max(self.peak, self.encoded_peak)

    def blocks(self) -> Iterator[NDArray[np.float64]]:
        """左右の音を、先頭から少しずつ返す。最大振幅を超えた部分は切り詰めない。"""
        self.peak = 0.0
        for start in range(0, self.length, _BLOCK):
            block = self._mixer.render(start, min(_BLOCK, self.length - start), self._tracks)
            if self._fade_start is not None and start + len(block) > self._fade_start:
                times = np.arange(start, start + len(block)) - self._fade_start
                block *= np.clip(1 - times / self._fade_length, 0, 1)[:, None] ** 2
            self.peak = max(self.peak, float(np.abs(block).max()))
            if self.progress:
                self.progress((start + len(block)) / self.length)
            yield block

    def warnings(self) -> list[Issue]:
        clipping = clipping_warnings(self._volume, self.peak)
        if not clipping and self.clipping:
            limit = self.safe_volume
            message = (
                "Ogg への圧縮で波形が変わり、再生時に音割れする可能性があります。"
                f"全体音量（volume）を {limit:g} 以下にするか、品質を上げてください（値は目安）。"
            )
            details = {"path": "volume", "value": self._volume, "allowed": [0, limit]}
            clipping = [Issue("clipping", message, details)]
        return [*self._mixer.warnings(), *clipping]


def used_tones(song: Song, tracks: Collection[str] | None = None) -> set[str]:
    """書き出すトラックに割り当てられた音色の ID を返す。"""
    used = [track for track in song["tracks"] if tracks is None or track["id"] in tracks]
    drums = {key["tone"] for track in used for key in track.get("keys", ())}
    return drums | {track["tone"] for track in used if "tone" in track}


def missing_tones(
    song: Song, warnings: list[Issue], tracks: Collection[str] | None = None
) -> list[Issue]:
    """使えない音色の警告から、書き出すトラックに必要なものを選び、エラーにして返す。"""
    used = used_tones(song, tracks)
    return [
        Issue("invalid_tone", warning.message, warning.details)
        for warning in warnings
        if warning.details["path"].partition(".")[2] in used
    ]


def save_wav(path: Path, recording: Recording, overwrite: bool) -> None:
    """16ビットのステレオの WAV に保存する。"""
    check_destination(path, overwrite)

    def write(file: BinaryIO) -> None:
        size = recording.length * _CHANNELS * _WIDTH
        ending = _loop_chunk(recording.loop, recording.sample_rate) if recording.loop else b""
        file.write(struct.pack("<4sI4s", b"RIFF", 4 + 24 + 8 + size + len(ending), b"WAVE"))
        rate, frame = recording.sample_rate, _CHANNELS * _WIDTH
        format_chunk = (b"fmt ", 16, 1, _CHANNELS, rate, rate * frame, frame, _WIDTH * 8)
        file.write(struct.pack("<4sIHHIIHH", *format_chunk))
        file.write(struct.pack("<4sI", b"data", size))
        for block in recording.blocks():
            file.write(to_pcm16(block).tobytes())
        file.write(ending)

    save_stream(path, overwrite, write, lambda saved: _verify_wav(saved, recording))


def save_ogg(path: Path, recording: Recording, quality: int, overwrite: bool, dry_run: bool) -> None:
    """Ogg Vorbis に変換して確かめ、dry_run でなければ保存する。"""
    check_destination(path, overwrite)
    library = load_library()
    loop = recording.loop
    try:
        content = ogg.encode(library, recording.blocks(), recording.sample_rate, quality)
        if loop:
            content = ogg.write_loop(content, loop.start, loop.length)
        channels, rate, length, peak = ogg.inspect(library, content)
        saved_loop = ogg.read_loop(content)
        if (channels, rate, length) != (_CHANNELS, recording.sample_rate, recording.length):
            raise ValueError("書き出した Ogg の形式か長さが、計算と一致しません")
        if not length or not math.isfinite(peak):
            raise ValueError("書き出した Ogg の音が正しくありません")
        if saved_loop != ((loop.start, loop.length) if loop else None):
            raise ValueError("書き出した Ogg のループが、計算と一致しません")
    except (ValueError, struct.error) as error:
        raise file_error("write_failed", path, str(error)) from error
    recording.encoded_peak = peak
    if not dry_run:
        save(path, content, overwrite)


def measure(recording: Recording) -> None:
    """保存せずに最大振幅を求める。"""
    for _ in recording.blocks():
        pass


def to_pcm16(samples: NDArray[np.float64]) -> NDArray[np.int16]:
    return np.rint(np.clip(samples, -1, 1) * 32767).astype("<i2")


def read_wav_loop(path: Path) -> Loop | None:
    """WAV に記録されたループを読む。"""
    with open(path, "rb") as file:
        file.seek(12)
        while len(header := file.read(8)) == 8:
            name, size = struct.unpack("<4sI", header)
            if name == b"smpl":
                values = struct.unpack("<15I", file.read(60))
                # 終了位置の標本もループに含まれる
                return Loop(values[11], values[12] - values[11] + 1)
            file.seek(size + size % 2, 1)
    return None


def _loop_chunk(loop: Loop, sample_rate: int) -> bytes:
    # 音の高さの基準（C4）と、終わりのない前向きのループ1つを表す
    sampler = (0, 0, round(1e9 / sample_rate), 60, 0, 0, 0, 1, 0)
    region = (0, 0, loop.start, loop.start + loop.length - 1, 0, 0)
    return struct.pack("<4sI15I", b"smpl", 60, *sampler, *region)


def _verify_wav(path: Path, recording: Recording) -> None:
    try:
        with wave.open(str(path), "rb") as file:
            actual = (file.getnchannels(), file.getsampwidth(), file.getframerate())
            length = file.getnframes()
        loop = read_wav_loop(path)
    except (wave.Error, EOFError, struct.error) as error:
        raise ValueError(f"書き出した WAV を読み戻せません（{error}）") from error
    if actual != (_CHANNELS, _WIDTH, recording.sample_rate) or not length:
        raise ValueError("書き出した WAV の形式が正しくありません")
    if length != recording.length or loop != recording.loop:
        raise ValueError("書き出した WAV の長さかループが、計算と一致しません")
