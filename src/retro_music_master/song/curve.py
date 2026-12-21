"""変化曲線の一部だけの変更。範囲の外側の値は変えない。

曲線は [tick, 値, つなぎ方] の並びとする。範囲は start 以上 end 未満とし、境目の前後に点を
補って、外側の値を保つ。
"""

from bisect import bisect_right
from collections.abc import Sequence
from typing import Any

type Points = list[list[Any]]


def value_at(curve: Points, tick: int, neutral: float | None) -> float:
    """tick での値を返す。点がなければ neutral とする。"""
    if not curve:
        assert neutral is not None
        return neutral
    index = bisect_right(curve, tick, key=lambda point: point[0])
    if index == 0:
        return curve[0][1]
    position, value, join = curve[index - 1]
    if index == len(curve) or join == "step":
        return value
    following = curve[index]
    return value + (following[1] - value) * (tick - position) / (following[0] - position)


def replace_range(
    curve: Points, start: int, end: int, inner: Points, neutral: float | None, close: bool
) -> Points:
    """範囲の点を inner に置き換える。close が偽なら、end の位置に点を補わない。"""
    left = [list(point) for point in curve if point[0] < start]
    right = [list(point) for point in curve if point[0] >= end]
    if start > 0 and (not left or left[-1][2] != "step"):
        edge = start - 1
        if left and left[-1][0] == edge:
            left[-1][2] = "step"
        else:
            left.append([edge, value_at(curve, edge, neutral), "step"])
    if (close or right) and (not right or right[0][0] != end):
        before = [point[2] for point in curve if point[0] < end]
        join = before[-1] if before else "linear"
        right.insert(0, [end, value_at(curve, end, neutral), join])
    return [*left, *inner, *right]


def standalone(points: Points, start: int) -> Points:
    """範囲の中で、最初の点より前と最後の点より後の値を、その点の値に保つ。"""
    inner = [list(point) for point in points]
    if inner[0][0] > start:
        inner.insert(0, [start, inner[0][1], "step"])
    inner[-1][2] = "step"
    return inner


def add_offsets(
    curve: Points, start: int, end: int, offsets: Sequence[tuple[int, float]], neutral: float
) -> Points:
    """元の曲線に、折れ線 offsets の値を足した、範囲の中の点を返す。"""
    ticks = {start, *(tick for tick, _ in offsets)}
    previous = None
    for point in curve:
        if start <= point[0] < end:
            ticks.add(point[0])
        if previous and previous[2] == "step" and start < point[0] <= end:
            # 階段の変化が斜めにならないよう、直前まで元の値を保つ
            ticks.add(point[0] - 1)
        previous = point
    line = [[tick, offset, "linear"] for tick, offset in offsets]
    return [
        [tick, value_at(curve, tick, neutral) + value_at(line, tick, 0), "linear"]
        for tick in sorted(ticks)
        if tick < end
    ]


def vibrato(start: int, end: int, depth: float, period: int) -> list[tuple[int, float]]:
    """0 から始まり、上下に depth ずつ揺れて 0 に戻る折れ線を返す。"""
    offsets = [(start, 0.0)]
    for number in range((end - start) * 2 // period + 1):
        tick = start + (2 * number + 1) * period // 4
        if tick >= end:
            break
        offsets.append((tick, -depth if number % 2 else depth))
    return [*offsets, (end, 0.0)]
