"""The editor's playhead."""
from __future__ import annotations

import math

SPEEDS = (0.1, 0.25, 0.5, 1.0, 1.5, 2.0, 4.0)


def advance(time: float, delta: float, start: float, end: float, loop: bool) -> tuple[float, bool]:
    """The next time inside ``start``–``end`` and whether playback goes on."""
    length = end - start
    if length <= 0:
        return start, False
    if time < start or time > end:
        time = start
    time += delta
    if time < end:
        return time, True
    return (start + math.fmod(time - start, length), True) if loop else (end, False)


def clip(play_range: tuple[float, float] | None, duration: float) -> tuple[float, float]:
    """The part of the animation that plays."""
    if play_range is None:
        return 0.0, duration
    start, end = max(0.0, play_range[0]), min(duration, play_range[1])
    return (start, end) if end - start >= 0.01 else (0.0, duration)
