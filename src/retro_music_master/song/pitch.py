"""音名とノート番号の換算。中央のドを C4（60）とする。"""

import re

LOWEST_NOTE = 24
HIGHEST_NOTE = 119

_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_PATTERN = re.compile(r"([A-G])([#b]?)(-?[0-9]{1,2})")


def note_name(number: int) -> str:
    return f"{_NAMES[number % 12]}{number // 12 - 1}"


def note_number(name: str) -> int:
    """音名をノート番号にする。範囲は調べない。"""
    match = _PATTERN.fullmatch(name)
    if not match:
        raise ValueError(f"音名として読めません: {name}（例: C5、F#4、Bb3）")
    step, accidental, octave = match.groups()
    shift = {"": 0, "#": 1, "b": -1}[accidental]
    return (int(octave) + 1) * 12 + _STEPS[step] + shift
