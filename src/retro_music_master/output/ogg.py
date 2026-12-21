"""Ogg Vorbis への変換と、ループ情報の読み書き。

soundfile には任意のコメントを加える機能がないため、変換した後にコメントの部分だけを
書き換える。音の部分は変えない。
"""

import io
import struct
from collections.abc import Iterable
from types import ModuleType

import numpy as np
from numpy.typing import NDArray

MAXIMUM_QUALITY = 10
DEFAULT_QUALITY = 6

# 長い音を一度に渡すと、soundfile の内部の処理が異常終了する
_BLOCK = 4096
_CHANNELS = 2
_HEADER = struct.Struct("<4sBBqIIIB")
_COMMENT = b"\x03vorbis"
_LOOP_NAMES = ("LOOPSTART", "LOOPLENGTH")


def encode(
    library: ModuleType, blocks: Iterable[NDArray[np.float64]], sample_rate: int, quality: int
) -> bytes:
    """ステレオの音を変換する。失敗した場合は ValueError にする。"""
    buffer = io.BytesIO()
    try:
        with library.SoundFile(
            buffer,
            "w",
            sample_rate,
            _CHANNELS,
            "VORBIS",
            format="OGG",
            compression_level=1 - quality / MAXIMUM_QUALITY,
        ) as file:
            for block in blocks:
                samples = np.clip(block, -1, 1).astype(np.float32)
                for start in range(0, len(samples), _BLOCK):
                    file.write(samples[start : start + _BLOCK])
    except (library.SoundFileError, OSError) as error:
        raise ValueError(f"Ogg に変換できません（{error}）") from error
    return buffer.getvalue()


def inspect(library: ModuleType, content: bytes) -> tuple[int, int, int, float]:
    """復号し、チャンネル数、サンプルレート、長さ、最大振幅を返す。"""
    length, peak = 0, 0.0
    try:
        with library.SoundFile(io.BytesIO(content)) as file:
            while len(block := file.read(_BLOCK, dtype="float32", always_2d=True)):
                length += len(block)
                peak = max(peak, float(np.abs(block).max()))
            return file.channels, file.samplerate, length, peak
    except (library.SoundFileError, OSError) as error:
        raise ValueError(f"書き出した Ogg を読み戻せません（{error}）") from error


def write_loop(content: bytes, start: int, length: int) -> bytes:
    """ループの開始と長さを、コメントに加える。"""
    pages, (comment, setup), rest = _read_headers(content)
    vendor, comments = _read_comments(comment)
    added = zip(_LOOP_NAMES, (start, length), strict=True)
    comments = [item for item in comments if item.partition(b"=")[0].decode() not in _LOOP_NAMES]
    comments += [f"{name}={value}".encode() for name, value in added]
    packed = [struct.pack("<I", len(vendor)), vendor, struct.pack("<I", len(comments))]
    for item in comments:
        packed += (struct.pack("<I", len(item)), item)
    comment = _COMMENT + b"".join(packed) + b"\x01"
    # ページ数を変えなければ、後に続く音のページの番号と検査値を直さずに済む
    serial = struct.unpack_from("<I", content, 14)[0]
    headers = _build_pages([comment, setup], [number for number, _ in pages[1:]], serial)
    return content[: pages[0][1]] + headers + content[rest:]


def read_loop(content: bytes) -> tuple[int, int] | None:
    _, (comment, _), _ = _read_headers(content)
    values = {}
    for item in _read_comments(comment)[1]:
        name, _, value = item.partition(b"=")
        values[name.decode("ascii", "replace").upper()] = value
    if not set(_LOOP_NAMES) <= set(values):
        return None
    return int(values["LOOPSTART"]), int(values["LOOPLENGTH"])


def _checksum(page: bytes) -> int:
    """検査値を返す。計算の間、ページの中の検査値の欄は 0 とする。"""
    value = 0
    for byte in page:
        value = (value << 8) & 0xFFFFFFFF ^ _CHECKSUMS[value >> 24 ^ byte]
    return value


def _checksum_table() -> list[int]:
    table = []
    for byte in range(256):
        value = byte << 24
        for _ in range(8):
            value = (value << 1) & 0xFFFFFFFF ^ (0x04C11DB7 if value >> 31 else 0)
        table.append(value)
    return table


_CHECKSUMS = _checksum_table()


def _read_headers(content: bytes) -> tuple[list[tuple[int, int]], list[bytes], int]:
    """先頭のページの番号と終わり、2つ目と3つ目のパケット、音のページの始まりを返す。"""
    pages: list[tuple[int, int]] = []
    packets = [b""]
    position = 0
    while len(packets) < 4:
        header = content[position : position + _HEADER.size]
        if len(header) < _HEADER.size or header[:4] != b"OggS":
            raise ValueError("Ogg のページが正しくありません")
        number, count = _HEADER.unpack(header)[5], header[-1]
        position += _HEADER.size
        sizes = content[position : position + count]
        position += count
        for size in sizes:
            packets[-1] += content[position : position + size]
            position += size
            if size < 255:
                packets.append(b"")
        pages.append((number, position))
    comment, setup = packets[1:3]
    if len(packets) != 4 or packets[3] or not comment.startswith(_COMMENT):
        raise ValueError("Ogg の先頭の情報が正しくありません")
    return pages, [comment, setup], position


def _read_comments(packet: bytes) -> tuple[bytes, list[bytes]]:
    def take(position: int) -> tuple[bytes, int]:
        (size,) = struct.unpack_from("<I", packet, position)
        end = position + 4 + size
        if end > len(packet):
            raise ValueError("Ogg のコメントが正しくありません")
        return packet[position + 4 : end], end

    vendor, position = take(len(_COMMENT))
    (count,) = struct.unpack_from("<I", packet, position)
    position += 4
    comments = []
    for _ in range(count):
        item, position = take(position)
        comments.append(item)
    return vendor, comments


def _build_pages(packets: list[bytes], numbers: list[int], serial: int) -> bytes:
    """2ページ目以降の見出しを、元と同じページ数で作り直す。"""
    sizes: list[int] = []
    ends = []
    for packet in packets:
        sizes += [255] * (len(packet) // 255) + [len(packet) % 255]
        ends.append(len(sizes))
    data = b"".join(packets)
    # 1ページには 255 区分まで入る
    share = -(-len(sizes) // len(numbers))
    if share > 255:
        raise ValueError("Ogg のコメントが長すぎます")
    result = []
    first = position = 0
    for number in numbers:
        table = sizes[first : first + share]
        body = data[position : position + sum(table)]
        continued = first > 0 and sizes[first - 1] == 255
        last = first + len(table)
        # この中で終わるパケットがないページの時刻は -1 とする
        time = 0 if any(first < end <= last for end in ends) else -1
        fields = (b"OggS", 0, int(continued), time, serial, number)
        page = _HEADER.pack(*fields, 0, len(table)) + bytes(table) + body
        page = page[:22] + struct.pack("<I", _checksum(page)) + page[26:]
        result.append(page)
        first, position = last, position + len(body)
    return b"".join(result)
