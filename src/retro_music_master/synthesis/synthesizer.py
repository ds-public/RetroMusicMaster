"""1音ずつの合成と、その結果の再利用。"""

import hashlib
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any

import numpy as np
import retro_synth
from numpy.typing import NDArray

type Wave = NDArray[np.float32]

_MAXIMUM_CACHE_BYTES = 256 * 1024 * 1024


class Synthesizer:
    """強さを掛ける前の音を合成する。同じ音は1回だけ合成する。"""

    def __init__(self, sample_rate: int) -> None:
        self.sample_rate = sample_rate
        self._waves: OrderedDict[tuple[Any, ...], Wave] = OrderedDict()
        self._bytes = 0

    def wave(
        self,
        digest: str,
        tone: Mapping[str, Any],
        frequency: float | NDArray[np.float64],
        length: int,
        overrides: Mapping[str, float | NDArray[np.float64]] | None = None,
    ) -> Wave:
        """余韻を含む波形を返す。digest は音色の内容、length は離鍵までの標本数、overrides は
        置き換える音色の項目を示す。
        """
        replaced = tuple((name, _mark(value)) for name, value in (overrides or {}).items())
        key = (digest, _mark(frequency), length, replaced)
        wave = self._waves.get(key)
        if wave is not None:
            self._waves.move_to_end(key)
            return wave
        rendered = retro_synth.render(tone, frequency, 1.0, length, self.sample_rate, overrides)
        wave = rendered.astype(np.float32)
        wave.flags.writeable = False
        self._waves[key] = wave
        self._bytes += wave.nbytes
        # 今回の音は、上限を超える長さでも残す
        while self._bytes > _MAXIMUM_CACHE_BYTES and len(self._waves) > 1:
            self._bytes -= self._waves.popitem(last=False)[1].nbytes
        return wave


def _mark(value: float | NDArray[np.float64]) -> float | bytes:
    """同じ値かを、短い形で比べられるようにする。"""
    return hashlib.sha256(value.tobytes()).digest() if isinstance(value, np.ndarray) else value
