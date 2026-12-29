"""Spine attachment timeline interpolation, independent of the native renderer."""
from __future__ import annotations

import copy
import math

from ..studio.animation_editing import AnimationEditingError
from ..studio.editor_session import decode_bone_track, encode_bone_track
from ..studio.spine_sequence import MAX_PHASE, epsilon
from . import curves

_HANDLES = ("curve", "c2", "c3", "c4")


def _ease(left, right, version):
    """Each segment has its own scalar curve from 0 to 1 shared by all vertex coordinates."""
    return decode_bone_track([{k: v for k, v in left.items() if k in (*_HANDLES, "time")},
                              {"time": right["time"], "value": 1.}], "deform", version, fields=("value",))


def _interpolate(left, right, t):
    points = {}
    for frame, factor in ((left, 1 - t), (right, t)):
        for i, x in enumerate(frame.get("vertices", ()), frame.get("offset", 0)):
            points[i] = points.get(i, 0.) + x * factor
    used = [i for i, x in points.items() if x]
    if not used:
        return {}
    first, last = min(used), max(used)
    if first < 0 or last - first > 2_000_000:
        raise AnimationEditingError("Invalid deformation offsets.")
    return {"offset": first, "vertices": [points.get(i, 0.) for i in range(first, last + 1)]}


def _set_ease(row, key, end, version):
    for field in _HANDLES:
        row.pop(field, None)
    if key.get("interpolation") == curves.BEZIER and key["value"] == end["value"]:
        raise AnimationEditingError("This deformation curve doubles back at the cut. Move the boundary slightly.")
    key = {**key, "value": 0.}
    key.pop("bezier_value_scale", None)
    encoded = encode_bone_track([key, {"time": end["time"], "value": 1.}], "deform",
                                version, end["time"], fields=("value",))[0]
    row.update({k: v for k, v in encoded.items() if k in _HANDLES})


def split_deform(keys: list[dict], time: float, version: str, *, native=False) -> None:
    """Insert a boundary in a private copy. Interpolate offsets, never absolute mesh positions."""
    for i, (left, right) in enumerate(zip(keys, keys[1:], strict=False)):
        if left.get("time", 0) < time < right["time"]:
            segment = _ease(left, right, version)
            # A dragged vertex starts at the native pose. Match the runtime's
            # ten chords there, while preserving editable handles on both sides.
            sampler = [dict(segment[0], bezier_free=True), segment[1]] if native else segment
            factor = curves.value_at(sampler, "value", time)
            (a, b, c), _ = curves.put(segment, time, {"value": factor}, exact=True)
            key = {"time": time, **_interpolate(left, right, factor)}
            _set_ease(left, a, b, version)
            _set_ease(key, b, c, version)
            keys.insert(i + 1, key)
            break


def trim_deform(raw, start, end, version, *, sample=False):
    keys = copy.deepcopy(raw)
    if keys:
        expanded = []
        for left, right in zip(keys, keys[1:], strict=False):
            expanded.append(left)
            if (left.get("curve") in (None, "stepped")
                    or not any(left.get("time", 0) < t < right["time"] for t in (start, end))):
                continue
            segment = _ease(left, right, version)
            if not sample and not segment[0].get("bezier_free"):
                continue
            segment[0]["bezier_free"] = True
            for field in _HANDLES:
                left.pop(field, None)
            for t in curves.sample_times(*segment, ("value",)):
                factor = curves.value_at(segment, "value", t)
                expanded.append({"time": t, **_interpolate(left, right, factor)})
        keys = [*expanded, keys[-1]]
    for t in start, end:
        split_deform(keys, t, version)
    if keys and start > keys[-1].get("time", 0):
        keys = [dict(keys[-1], time=start)]
    result = []
    for row in keys:
        time = row.get("time", 0)
        if start <= time <= end:
            if version.startswith("4.") and isinstance(row.get("curve"), list):
                row["curve"][0] -= start
                row["curve"][2] -= start
            result.append(dict(row, time=time - start))
    if result:
        for key in _HANDLES:
            result[-1].pop(key, None)
    return result


def trim_sequence(raw, start, end, version=""):
    """Restart a running sequence on its next original tick, retaining sub-frame phase."""
    keys, delay = [], 0.
    for row in raw:
        delay = row.get("delay", delay)
        if row.get("mode", "hold") != "hold" and delay <= 0:
            raise AnimationEditingError("A running sequence needs a positive frame delay.")
        keys.append(dict(row, time=row.get("time", 0.), delay=delay))
    result = [dict(key, time=key["time"] - start) for key in keys if start <= key["time"] <= end]
    if result and result[0]["time"] == 0:
        return result
    before = next((key for key in reversed(keys) if key["time"] < start), None)
    if before is None:
        return result
    first = dict(before, time=0.)
    if before.get("mode", "hold") != "hold":
        delay = before["delay"]
        elapsed = (start - before["time"]) / delay
        skipped = math.floor(elapsed + epsilon(version))
        first["index"] = before.get("index", 0) + skipped
        if first["index"] >= MAX_PHASE:
            raise AnimationEditingError("The sequence advances too far to retain its phase.")
        tick = (skipped + 1 - elapsed) * delay
        if tick <= end - start and (not result or tick < result[0]["time"] - 1e-8) and abs(skipped - elapsed) > epsilon(version):
            result.insert(0, dict(first, time=tick, index=first["index"] + 1))
    return [first, *result]
