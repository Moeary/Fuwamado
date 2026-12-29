"""Spine 4.1–4.3 image sequences and their discrete playback clock."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .animation_editing import AnimationEditingError, _number

MODES = ("hold", "once", "loop", "pingpong", "onceReverse", "loopReverse", "pingpongReverse")
# Spine packs the phase and a four-bit mode in a single float.
MAX_PHASE = (1 << 20) - 1


def _index(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise AnimationEditingError(f"Expected an index between {low} and {high}.")
    return value


def setup_key(version):
    return "setup" if version.startswith("4.3.") else "setupIndex"


@dataclass(frozen=True)
class Sequence:
    prefix: str
    count: int
    start: int = 1
    digits: int = 0
    setup: int = 0

    def __post_init__(self):
        if not isinstance(self.prefix, str):
            raise AnimationEditingError("Expected an atlas path.")
        _index(self.count, 1, 65536)
        _index(self.start, 0, 2**31 - self.count)
        _index(self.digits, 0, 32)
        _index(self.setup, 0, self.count - 1)

    @classmethod
    def read(cls, row, name, version):
        raw = row.get("sequence")
        if not isinstance(raw, dict):
            raise AnimationEditingError("Missing image sequence.")
        return cls(row.get("path") or row.get("name") or name, raw.get("count"), raw.get("start", 1),
                   raw.get("digits", 0), raw.get(setup_key(version), 0))

    @classmethod
    def detect(cls, path, regions):
        """Find a contiguous group around the selected region without changing its setup frame."""
        if not isinstance(path, str) or not (match := re.fullmatch(r"(.+?)([0-9]{1,10})", path)):
            return None
        prefix, suffix = match.groups()
        first = last = int(suffix)
        if first >= 2**31:
            return None
        digits = len(suffix) if suffix.startswith("0") else 0
        if not digits and first >= 10 and prefix + str(first - 1).zfill(len(suffix)) in regions:
            digits = len(suffix)
        while first and prefix + str(first - 1).zfill(digits) in regions:
            first -= 1
        while prefix + str(last + 1).zfill(digits) in regions:
            last += 1
        if first == last or path not in regions or last - first >= 65536 or last >= 2**31:
            return None
        return cls(prefix, last - first + 1, first, digits, int(suffix) - first)

    def path(self, index):
        return self.prefix + str(self.start + _index(index, 0, self.count - 1)).zfill(self.digits)

    def contains(self, path):
        if not path.startswith(self.prefix):
            return False
        suffix = path[len(self.prefix):]
        if not suffix.isascii() or not suffix.isdigit() or len(suffix) > 32:
            return False
        i = int(suffix) - self.start
        return 0 <= i < self.count and self.path(i) == path


def frames(keys, count):
    """Resolve inherited delays before insert, delete or trim."""
    if not isinstance(keys, list):
        raise AnimationEditingError("Expected a sequence timeline.")
    _index(count, 1, 65536)
    result, delay, last = [], 0., -1.
    for row in keys:
        if not isinstance(row, dict):
            raise AnimationEditingError("Invalid sequence key.")
        delay = _number(row.get("delay", delay), "delay")
        mode = row.get("mode", "hold")
        t = _number(row.get("time", 0.), "time")
        if (t < 0 or t <= last or mode not in MODES or delay < 0 or mode != "hold" and delay < 1e-6):
            raise AnimationEditingError("Invalid sequence key, time or delay.")
        index = _index(row.get("index", 0), 0, count - 1 if mode == "hold" else MAX_PHASE)
        result.append(dict(row, time=t, delay=delay, mode=mode, index=index))
        last = t
    return result


def epsilon(version):
    return .00001 if version.startswith("4.1.") else .0001


def frame_at(spec: Sequence, keys, seconds, version):
    row = next((k for k in reversed(keys) if k["time"] <= seconds), None)
    if row is None:
        return spec.setup
    index, mode, count = row["index"], row["mode"], spec.count
    if mode == "hold":
        return index
    index += math.floor((seconds - row["time"]) / row["delay"] + epsilon(version))
    if mode.startswith("pingpong"):
        period = 2 * (count - 1)
        index = index % period if period else 0
        index = min(index, period - index)
    elif mode.startswith("loop"):
        index %= count
    else:
        index = min(index, count - 1)
    return count - 1 - index if mode.endswith("Reverse") else index
