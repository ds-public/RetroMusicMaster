"""変化曲線を、標本の位置ごとの値にする。"""

from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from numpy.typing import NDArray


class SampledCurve:
    """tick の上の曲線を、曲頭からの標本の位置で読む。

    曲末より後の点は使わない。直線は tick の上で引くため、途中でテンポが変わる場合は、
    その位置でも値を求めておく。
    """

    def __init__(
        self,
        points: Sequence[Sequence[Any]],
        tempo_ticks: Sequence[int],
        end: int,
        sample: Callable[[int], int],
    ) -> None:
        used = [point for point in points if point[0] <= end]
        positions: list[int] = []
        values: list[float] = []

        def add(tick: int, value: float) -> None:
            positions.append(sample(tick))
            values.append(value)

        for (tick, value, join), following in zip(used, used[1:], strict=False):
            add(tick, value)
            if join == "step":
                # 同じ位置に2つの値を置き、次の点で瞬時に切り替える
                add(following[0], value)
                continue
            slope = (following[1] - value) / (following[0] - tick)
            for change in tempo_ticks:
                if tick < change < following[0]:
                    add(change, value + slope * (change - tick))
        if used:
            add(used[-1][0], used[-1][1])
        self._positions = np.array(positions, np.float64)
        self._values = np.array(values, np.float64)

    def __bool__(self) -> bool:
        return len(self._values) > 0

    def at(self, positions: NDArray[np.int64]) -> NDArray[np.float64]:
        return np.interp(positions, self._positions, self._values)
