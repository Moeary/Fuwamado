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
    for frame, following in zip(frames, frames[1:], strict=False):
        if time < following["time"] - 1e-9:
            if time <= frame["time"] + 1e-9 and frame.get("interpolation") != INVERSE_STEPPED:
                return frame[channel]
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
    if frame.get("bezier_free"):
        # Spine scans its ten line segments in order, including on a curve
        # whose time coordinate doubles back. A monotone inverse would skip a branch.
        x, y = 0., 0.
        for i in range(1, 11):
            u = _bezier(0., x1, x2, 1., i / 10)
            v = _bezier(0., y1, y2, end, i / 10)
            if u >= part and u > x:
                return frame[channel] + height * (y + (v - y) * (part - x) / (u - x))
            x, y = u, v
        return following[channel]
    return frame[channel] + height * _bezier(0.0, y1, y2, end, _parameter_at(x1, x2, part))


def sample_times(frame, following, fields):
    """Knots of the runtime approximation for a nonmonotone Spine segment."""
    times = set()
    span = following["time"] - frame["time"]
    for field in fields:
        x1, _, x2, _ = frame["bezier"][field]
        previous = high = 0.
        for i in range(1, 11):
            x = _bezier(0., x1, x2, 1., i / 10)
            if x > high:
                if previous < high and high:
                    times.add(high + min(1e-4, (x - high) * .5))
                high = x
                times.add(high)
            previous = x
    result, previous = [], frame["time"]
    for t in sorted(frame["time"] + x * span for x in times if 0. < x < 1.):
        # Playback times are floats in the SDK. Avoid two keys rounding to one.
        if min(t - previous, following["time"] - t) > 2e-7 * max(1., abs(t)):
            result.append(t)
            previous = t
    return result


def _parameter_at(x1: float, x2: float, part: float) -> float:
    """Invert the monotone time coordinate of a cubic segment."""
    if x1 == 1 / 3 and x2 == 2 / 3:
        return part
    low, high = 0.0, 1.0
    for _ in range(32):
        middle = (low + high) / 2
        x = _bezier(0.0, x1, x2, 1.0, middle)
        if x == part:
            return middle
        if x < part:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def _bezier(a: float, b: float, c: float, d: float, t: float) -> float:
    s = 1 - t
    return s * s * s * a + 3 * s * s * t * b + 3 * s * t * t * c + t * t * t * d


def index_at(frames: Sequence[dict], time: float) -> int | None:
    return next((i for i, f in enumerate(frames) if abs(f["time"] - time) < SAME_TIME), None)


def _split_segment(start: dict, key: dict, end: dict, channel: str) -> None:
    """Split the actual cubic at the playhead, retaining its endpoint tangents."""
    x1, _, x2, _ = start.get("bezier", {}).get(channel, EASE)
    t = _parameter_at(x1, x2, (key["time"] - start["time"]) / (end["time"] - start["time"]))

    def mix(a, b):
        return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t

    # de Casteljau subdivision. If the author supplied a different value,
    # move just the two handles next to the new key by the same amount.
    p, q = handles(start, end, channel)
    left = mix((start["time"], start[channel]), p)
    center = mix(p, q)
    right = mix(q, (end["time"], end[channel]))
    incoming, outgoing = mix(left, center), mix(center, right)
    dy = key[channel] - mix(incoming, outgoing)[1]
    incoming = incoming[0], incoming[1] + dy
    outgoing = outgoing[0], outgoing[1] + dy
    for a, b, first, second in ((start, key, left, incoming), (key, end, outgoing, right)):
        width = b["time"] - a["time"]
        height = b[channel] - a[channel]
        if abs(height) <= 1e-12:
            height = 1.0
            a.setdefault("bezier_value_scale", {})[channel] = height
        elif "bezier_value_scale" in a:
            a["bezier_value_scale"].pop(channel, None)
        a.setdefault("bezier", {})[channel] = [
            max(0.0, min(1.0, (first[0] - a["time"]) / width)), (first[1] - a[channel]) / height,
            max(0.0, min(1.0, (second[0] - a["time"]) / width)), (second[1] - a[channel]) / height,
        ]


def _split_shared(before, new, after, channels) -> None:
    """Subdivide Spine 3.8's single normalized easing curve even if one axis is flat."""
    channel = next(iter(channels))
    control = before.get("bezier", {}).get(channel, EASE)
    start = {"time": before["time"], "value": 0.0, "interpolation": BEZIER, "bezier": {"value": control}}
    end = {"time": after["time"], "value": 1.0}
    key = {"time": new["time"], "value": _between(start, end, "value", new["time"])}
    _split_segment(start, key, end, "value")
    for frame, part in ((before, start), (new, key)):
        frame["bezier"] = {c: list(part["bezier"]["value"]) for c in channels}
        frame["bezier_shared"] = True


def put(frames: Sequence[dict], time: float, values: dict[str, float], *, exact: bool = False) -> tuple[Frames, int]:
    """Key ``values`` at ``time``; a key already there changes and keeps its curve."""
    result = copy.deepcopy(list(frames))
    index = next((i for i, f in enumerate(result) if f["time"] == time), None) if exact else index_at(result, time)
    if index is not None:
        result[index].update(values)
        return result, index
    index = sum(f["time"] < time for f in result)
    before = result[index - 1] if index else None
    kind = before.get("interpolation", LINEAR) if before else LINEAR
    result.insert(index, {"time": time, **values, "interpolation": kind})
    if before is not None and kind == BEZIER:
        if index + 1 < len(result):
            if before.get("bezier_shared"):
                _split_shared(before, result[index], result[index + 1], values)
            else:
                for channel in values:
                    _split_segment(before, result[index], result[index + 1], channel)
        else:
            before.pop("bezier", None)
            before.pop("bezier_value_scale", None)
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
        result[index].pop("bezier_free", None)
    return result


def move_handle(frames: Sequence[dict], index: int, channel: str, which: int, time: float, value: float) -> Frames:
    """Drag control point 0 or 1 of the segment after key ``index``."""
    result = copy.deepcopy(list(frames))
    frame, following = result[index], result[index + 1]
    points = list(frame.get("bezier", {}).get(channel, EASE))
    scale = scale_of(frame, following, channel)
    x = max(0.0, min(1.0, (time - frame["time"]) / (following["time"] - frame["time"])))
    if not frame.get("bezier_free"):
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
