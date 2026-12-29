"""Edits on a contiguous set of keys. The source frames and the clipboard never change."""
from __future__ import annotations

import copy
import math
from collections.abc import Sequence
from dataclasses import dataclass

from . import curves


class EditProblem(ValueError):
    """A localizable explanation, before committing any of a set of tracks."""


@dataclass(frozen=True, slots=True)
class Block:
    key: object
    channels: tuple[str, ...]
    frames: tuple[dict, ...]


@dataclass(frozen=True, slots=True)
class Clipboard:
    family: str
    blocks: tuple[Block, ...]

    @property
    def count(self) -> int:
        return sum(len(b.frames) for b in self.blocks)


def indices(frames: Sequence[dict], span: tuple[float, float]) -> list[int]:
    return [i for i, f in enumerate(frames) if span[0] - 1e-8 <= f["time"] <= span[1] + 1e-8]


def capture(key, channels, frames, span) -> Block:
    keys = []
    for i in indices(frames, span):
        frame = copy.deepcopy(frames[i])
        frame["time"] = max(0.0, frame["time"] - span[0])
        keys.append(frame)
    return Block(key, channels, tuple(keys))


def merge(frames: Sequence[dict], incoming: Sequence[dict], duration: float, *, replace: bool = False) -> list[dict]:
    """Merge sorted keys without joining close neighbours or silently dropping any source key."""
    result = []
    cursor = 0
    last = -1.0
    for frame in incoming:
        t = frame["time"]
        if not math.isfinite(t) or t < -1e-8 or t > duration + 1e-8:
            raise EditProblem("outside")
        t = min(duration, max(0.0, t))
        if t - last < curves.SAME_TIME - 1e-10:
            raise EditProblem("collision")
        last = t
        while cursor < len(frames) and frames[cursor]["time"] <= t - curves.SAME_TIME:
            result.append(frames[cursor])
            cursor += 1
        if cursor < len(frames) and frames[cursor]["time"] < t + curves.SAME_TIME:
            if not replace or abs(frames[cursor]["time"] - t) > 1e-7:
                raise EditProblem("collision")
            cursor += 1
            if cursor < len(frames) and frames[cursor]["time"] < t + curves.SAME_TIME:
                raise EditProblem("collision")
        result.append({**frame, "time": t})
    return copy.deepcopy([*result, *frames[cursor:]])


def paste(frames, block: Block, at: float, duration: float, *, replace: bool = False) -> list[dict]:
    moved = [{**frame, "time": frame["time"] + at} for frame in block.frames]
    return merge(frames, moved, duration, replace=replace)


def _segment(target, source, following, channels, inverse: bool):
    """Reverse direction and the two handles of the segment, including non-flat handles on equal endpoints."""
    if "bezier_shared" in source:
        target["bezier_shared"] = source["bezier_shared"]
    else:
        target.pop("bezier_shared", None)
    kind = source.get("interpolation", curves.LINEAR)
    if kind == curves.STEPPED and not inverse:
        raise EditProblem("step")
    target["interpolation"] = {curves.STEPPED: curves.INVERSE_STEPPED, curves.INVERSE_STEPPED: curves.STEPPED}.get(kind, kind)
    if kind != curves.BEZIER:
        return
    if source.get("bezier_free"):
        target["bezier_free"] = True
    target["bezier"] = {}
    for channel in channels:
        x1, y1, x2, y2 = source.get("bezier", {}).get(channel, curves.EASE)
        if source.get("bezier_shared"):
            target["bezier"][channel] = [1 - x2, 1 - y2, 1 - x1, 1 - y1]
            continue
        old_scale = curves.scale_of(source, following, channel)
        delta = following[channel] - source[channel]
        new_scale = -delta if abs(delta) > 1e-12 else 1.0
        if abs(delta) <= 1e-12:
            target.setdefault("bezier_value_scale", {})[channel] = new_scale
        target["bezier"][channel] = [1 - x2, (y2 * old_scale - delta) / new_scale,
                                      1 - x1, (y1 * old_scale - delta) / new_scale]


def _reversed(selected, span, channels, inverse):
    result = []
    for i in reversed(range(len(selected))):
        frame = copy.deepcopy(selected[i])
        frame["time"] = span[0] + span[1] - frame["time"]
        for field in ("interpolation", "bezier", "bezier_value_scale", "bezier_free"):
            frame.pop(field, None)
            # The segment leaving the selected interval still points forward.
            if not i and field in selected[-1]:
                frame[field] = copy.deepcopy(selected[-1][field])
        if i:
            _segment(frame, selected[i - 1], selected[i], channels, inverse)
        result.append(frame)
    return result


def transform(frames: Sequence[dict], span: tuple[float, float], operation: str, *, channels: tuple[str, ...],
              duration: float, fps: float, amount: float = 0.0, inverse: bool = False) -> list[dict]:
    """Compose a new track. Only after every chosen track succeeds should the caller record an edit."""
    chosen = indices(frames, span)
    if not chosen:
        raise EditProblem("empty")
    if not math.isfinite(amount):
        raise EditProblem("number")
    first, end = chosen[0], chosen[-1] + 1
    outside = [*frames[:first], *frames[end:]]
    selected = copy.deepcopy(list(frames[first:end]))
    if operation == "delete":
        return copy.deepcopy(outside)
    if operation == "reverse":
        selected = _reversed(selected, span, channels, inverse)
    elif operation in ("shift", "stretch", "snap", "offset"):
        if operation == "stretch" and amount <= 0:
            raise EditProblem("positive")
        for frame in selected:
            t = frame["time"]
            if operation == "stretch":
                frame["time"] = span[0] + (t - span[0]) * amount
            elif operation == "shift":
                frame["time"] = t + amount / fps
            elif operation == "snap":
                frame["time"] = min(duration, round(t * fps) / fps)
            else:
                for channel in channels:
                    frame[channel] += amount
    elif operation in (curves.STEPPED, curves.LINEAR, curves.BEZIER):
        for frame in selected:
            frame.pop("bezier", None)
            frame.pop("bezier_value_scale", None)
            frame.pop("bezier_free", None)
            frame["interpolation"] = operation
    else:
        raise ValueError(operation)
    return merge(outside, selected, duration)
