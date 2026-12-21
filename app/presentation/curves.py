"""Keyframes of one track, without a UI framework.

A frame is a dict as app/studio reads and writes it: ``time``, one number per
channel (``value``, or ``x`` and ``y``), ``interpolation`` (linear, stepped,
inverse_stepped, bezier) towards the next frame, and for a Bezier ``bezier``:
``{channel: [x1, y1, x2, y2]}`` relative to the segment.  A flat segment has no
height to be relative to; ``bezier_value_scale`` then gives one.  With
``bezier_shared`` (Spine 3.8) the curve says how far the value got, so a flat
segment stays flat.
"""
from __future__ import annotations

import copy
from collections.abc import Sequence

LINEAR, STEPPED, INVERSE_STEPPED, BEZIER = "linear", "stepped", "inverse_stepped", "bezier"
SAME_TIME = 1e-4  # seconds; two keys cannot be closer
EASE = [0.25, 0.0, 0.75, 1.0]
Frames = list[dict]


def scale_of(frame: dict, following: dict, channel: str) -> float:
    height = following[channel] - frame[channel]
    if frame.get("bezier_shared"):
        return height
    return frame.get("bezier_value_scale", {}).get(channel, height if abs(height) > 1e-12 else 1.0)


def handles(frame: dict, following: dict, channel: str) -> tuple[tuple[float, float], tuple[float, float]]:
    """A Bezier segment's control points as (time, value)."""
    x1, y1, x2, y2 = frame.get("bezier", {}).get(channel, EASE)
    width, height = following["time"] - frame["time"], scale_of(frame, following, channel)
    return ((frame["time"] + x1 * width, frame[channel] + y1 * height),
            (frame["time"] + x2 * width, frame[channel] + y2 * height))


def value_at(frames: Sequence[dict], channel: str, time: float) -> float | None:
    if not frames:
        return None
    if time <= frames[0]["time"]:
        return frames[0][channel]
    for frame, following in zip(frames, frames[1:], strict=False):
        if time < following["time"]:
            return _between(frame, following, channel, time)
    return frames[-1][channel]


def _between(frame: dict, following: dict, channel: str, time: float) -> float:
    kind = frame.get("interpolation", LINEAR)
    if kind == STEPPED:
        return frame[channel]
    if kind == INVERSE_STEPPED:
        return following[channel]
    part = (time - frame["time"]) / (following["time"] - frame["time"])
    if kind != BEZIER:
        return frame[channel] + (following[channel] - frame[channel]) * part
    x1, y1, x2, y2 = frame.get("bezier", {}).get(channel, EASE)
    height = scale_of(frame, following, channel)
    if height == 0:
        return frame[channel]
    end = (following[channel] - frame[channel]) / height
    low, high = 0.0, 1.0
    for _ in range(24):  # the time of a Bezier only grows, so halving finds its parameter
        middle = (low + high) / 2
        if _bezier(0.0, x1, x2, 1.0, middle) < part:
            low = middle
        else:
            high = middle
    return frame[channel] + height * _bezier(0.0, y1, y2, end, low)


def _bezier(a: float, b: float, c: float, d: float, t: float) -> float:
    s = 1 - t
    return s * s * s * a + 3 * s * s * t * b + 3 * s * t * t * c + t * t * t * d


def index_at(frames: Sequence[dict], time: float) -> int | None:
    return next((i for i, f in enumerate(frames) if abs(f["time"] - time) < SAME_TIME), None)


def put(frames: Sequence[dict], time: float, values: dict[str, float]) -> tuple[Frames, int]:
    """Key ``values`` at ``time``; a key already there changes and keeps its curve."""
    result = copy.deepcopy(list(frames))
    if (index := index_at(result, time)) is not None:
        result[index].update(values)
        return result, index
    index = sum(f["time"] < time for f in result)
    before = result[index - 1] if index else None
    kind = before.get("interpolation", LINEAR) if before else LINEAR
    result.insert(index, {"time": time, **values, "interpolation": kind})
    if before is not None and kind == BEZIER:  # its handles were made for a longer segment
        for frame in result[index - 1:index + 1]:
            frame.pop("bezier", None)
            frame.pop("bezier_value_scale", None)
    return result, index


def remove(frames: Sequence[dict], index: int) -> Frames:
    result = copy.deepcopy(list(frames))
    del result[index]
    return result


def move(frames: Sequence[dict], index: int, *, time: float | None = None, values: dict[str, float] | None = None,
         duration: float, limits: tuple[float, float] | None = None) -> Frames:
    """Drag a key; it stays between its neighbours and inside the animation."""
    result = copy.deepcopy(list(frames))
    frame = result[index]
    if time is not None:
        low = result[index - 1]["time"] + 2 * SAME_TIME if index else 0.0
        high = result[index + 1]["time"] - 2 * SAME_TIME if index + 1 < len(result) else duration
        frame["time"] = max(low, min(high, time))
    for channel, value in (values or {}).items():
        frame[channel] = max(limits[0], min(limits[1], value)) if limits else value
    return result


def interpolate(frames: Sequence[dict], index: int, kind: str) -> Frames:
    result = copy.deepcopy(list(frames))
    result[index]["interpolation"] = kind
    if kind != BEZIER:
        result[index].pop("bezier", None)
        result[index].pop("bezier_value_scale", None)
    return result


def move_handle(frames: Sequence[dict], index: int, channel: str, which: int, time: float, value: float) -> Frames:
    """Drag control point 0 or 1 of the segment after key ``index``."""
    result = copy.deepcopy(list(frames))
    frame, following = result[index], result[index + 1]
    points = list(frame.get("bezier", {}).get(channel, EASE))
    scale = scale_of(frame, following, channel)
    x = max(0.0, min(1.0, (time - frame["time"]) / (following["time"] - frame["time"])))
    x = min(x, points[2]) if which == 0 else max(x, points[0])  # the first one never passes the second
    points[2 * which] = x
    if scale:
        points[2 * which + 1] = (value - frame[channel]) / scale
    frame.setdefault("bezier", {})[channel] = points
    if scale and abs(following[channel] - frame[channel]) <= 1e-12:
        frame.setdefault("bezier_value_scale", {})[channel] = scale
    return result


def bounds(frames: Sequence[dict], channels: Sequence[str], limits: tuple[float, float] | None) -> tuple[float, float]:
    """The values a curve view spans, with some room above and below."""
    if limits is not None:
        low, high = limits
    else:
        values = [f[c] for f in frames for c in channels] or [0.0]
        for frame, following in zip(frames, frames[1:], strict=False):
            if frame.get("interpolation") == BEZIER:
                values += [point[1] for c in channels for point in handles(frame, following, c)]
        low, high = min(values), max(values)
    room = max((high - low) * 0.1, 1e-3 if high > low else 1.0)
    return low - room, high + room
