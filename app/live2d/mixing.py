"""Deterministic parameter layers on an editor motion, independent of the player's effects clock."""
from __future__ import annotations

import asyncio
import math
from array import array
from bisect import bisect_right
from dataclasses import asdict, dataclass
from functools import cached_property

from . import baking

FORMAT = "fuwamado.live2d.mix"
KINDS = ("motion", "gaze", "blink", "breath", "wave")
MAX_LAYERS = 16
MAX_POINTS = 2048
EYES = ("parameyeballx", "parameyebally")
HEAD = ("paramanglex", "paramangley")
AXES = {key: axis for axis, names in enumerate(zip(EYES, HEAD, strict=True)) for key in names}


def _canon(identifier):
    return identifier.replace("_", "").lower()


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def _smooth(part):
    x = min(1., max(0., part))
    return x * x * (3 - 2 * x)


@dataclass(frozen=True)
class Layer:
    kind: str
    source: str = ""
    # Empty mask means all of this layer's targets. Position and fades are in base seconds.
    mask: tuple[str, ...] = ()
    muted: bool = False
    weight: float = 1.
    additive: bool = False
    start: float = 0.
    end: float = 0.
    fade_in: float = 0.
    fade_out: float = 0.
    offset: float = 0.
    speed: float = 1.
    repeat: bool = True
    reverse: bool = False
    period: float = 3.
    head: float = .35
    points: tuple[tuple[float, float, float], ...] = ()

    @classmethod
    def read(cls, data):
        try:
            if (not isinstance(data, dict) or not isinstance(data.get("mask", []), list)
                    or not isinstance(data.get("points", []), list) or len(data.get("points", ())) > MAX_POINTS
                    or not all(isinstance(row, list) for row in data.get("points", ()))):
                raise ValueError
            return cls(**{**data, "mask": tuple(data.get("mask", ())),
                          "points": tuple(tuple(p) for p in data.get("points", ()))})
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid motion layer.") from exc

    def targets(self, session):
        ids = session._parameters_by_id
        if self.kind == "motion":
            if self.source not in session.project.motions:
                raise ValueError(f"Missing motion: {self.source}")
            index = session.motion_index(self.source)
            available = set(index.tracks.get("Parameter", ()))
            for effect in index.tracks.get("Model", ()):
                available.update(session.effect_groups.get(effect, ()))
            return tuple(k for k in ids if k in available)
        if self.kind == "gaze":
            return tuple(k for k in ids if _canon(k) in AXES)
        if self.kind == "blink":
            return session.effect_groups["EyeBlink"]
        if self.kind == "breath":
            return tuple(k for k in ids if _canon(k) == "parambreath")
        return (self.source,) if self.source in ids else ()

    def checked(self, session, duration):
        if (self.kind not in KINDS or not isinstance(self.source, str)
                or any(type(flag) is not bool for flag in (self.muted, self.additive, self.repeat, self.reverse))
                or not all(_number(value, 0, 1) for value in (self.weight, self.head))
                or not all(_number(value, 0, 86_400) for value in (self.start, self.end, self.offset, self.fade_in, self.fade_out))
                or not _number(self.speed, .01, 16) or not _number(self.period, .05, 600)
                or not self.start < (self.end or duration) <= duration
                or len(self.points) > MAX_POINTS or not all(isinstance(p, str) for p in self.mask)):
            raise ValueError("Check layer settings and the active time range.")
        last = -1.
        for point in self.points:
            if (len(point) != 3 or not _number(point[0], 0., duration) or point[0] <= last
                    or not all(_number(n, -1, 1) for n in point[1:])):
                raise ValueError("Invalid gaze path.")
            last = point[0]
        targets = self.targets(session)
        if not targets or not set(self.mask).issubset(targets) or len(set(self.mask)) != len(self.mask):
            raise ValueError(f"No matching parameters for {self.source or self.kind}.")
        return self.mask or targets

    @cached_property
    def moments(self):
        return tuple(p[0] for p in self.points)

    def gaze(self, t):
        if not self.points:
            return 0., 0.
        end = bisect_right(self.moments, t)
        if end == 0 or end == len(self.points):
            return self.points[max(0, end - 1)][1:]
        left, right = self.points[end - 1:end + 1]
        f = _smooth((t - left[0]) / (right[0] - left[0]))
        return tuple(a + (b - a) * f for a, b in zip(left[1:], right[1:], strict=True))

    def signals(self, session, ids, t, cache):
        """Absolute values at full strength. Blinks close from the previous layer's value."""
        phase = (t - self.start) * self.speed + self.offset
        if self.kind == "motion":
            duration = session.project.motions[self.source]["Meta"]["Duration"]
            seconds = phase % duration if self.repeat and duration else min(duration, phase)
            if self.reverse:
                seconds = duration - seconds
            key = self.source, seconds
            if key not in cache:
                cache[key] = session.pose_at(*key)
            return cache[key]
        if self.kind == "gaze":
            xy = self.gaze(t)
        else:
            cycle = (phase % self.period) / self.period
            if self.kind == "blink":
                half = min(.13, self.period * .3)
                amount = _smooth(1 - abs(cycle - .5) * self.period / half)
            else:
                amount = .5 - .5 * math.cos(math.tau * cycle)
        result = {}
        for k in ids:
            info = session._parameters_by_id[k]
            low, rest, high = info["min"], info["default"], info["max"]
            if self.kind == "gaze":
                name = _canon(k)
                n = xy[AXES[name]] * (self.head if name in HEAD else 1.)
                result[k] = rest + (high - rest if n > 0 else rest - low) * n
            elif self.kind == "blink":
                result[k] = amount
            else:
                result[k] = low + (high - low) * amount
        return result


class Mix:
    """An immutable layer stack bound to a single revision of the source motion."""
    def __init__(self, session, source, layers, duration=4.):
        self.session = session
        self.source = source
        self.layers = tuple(layers)
        if source and source not in session.project.motions:
            raise ValueError("Missing base motion.")
        self.duration = session.project.motions[source]["Meta"]["Duration"] if source else duration
        if not _number(self.duration, 1e-6, 86_400) or len(self.layers) > MAX_LAYERS:
            raise ValueError("Check the duration and number of layers.")
        self.targets = tuple(layer.checked(session, self.duration) for layer in self.layers)

    def data(self):
        return {"format": FORMAT, "version": 1, "duration": self.duration, "layers": [
            {**asdict(layer), "mask": list(layer.mask), "points": [list(p) for p in layer.points]} for layer in self.layers]}

    @classmethod
    def read(cls, session, source, data):
        if (not isinstance(data, dict) or data.get("format") != FORMAT or data.get("version") != 1
                or not isinstance(data.get("layers"), list) or len(data["layers"]) > MAX_LAYERS):
            raise ValueError("Choose a Live2D mix preset.")
        return cls(session, source, [Layer.read(row) for row in data["layers"]], data.get("duration"))

    def frame(self, t):
        t = min(self.duration, max(0., t))
        base = self.session.pose_at(self.source, t)
        cache = {(self.source, t): base}
        values = dict(base)
        clipped = set()
        for layer, ids in zip(self.layers, self.targets, strict=True):
            end = layer.end or self.duration
            if layer.muted or not layer.start <= t <= end:
                continue
            w = layer.weight
            if layer.fade_in:
                w *= _smooth((t - layer.start) / layer.fade_in)
            if layer.fade_out:
                w *= _smooth((end - t) / layer.fade_out)
            if w <= 0:
                continue
            goal = layer.signals(self.session, ids, t, cache)
            for key in ids:
                info = self.session._parameters_by_id[key]
                cur = values[key]
                if layer.kind == "blink":
                    dest = cur + (max(0., info["min"]) - cur) * w * goal[key]
                else:
                    dest = cur + w * (goal[key] - (info["default"] if layer.additive else cur))
                if not math.isfinite(dest):
                    raise ValueError(f"Invalid value for {key}.")
                values[key] = max(info["min"], min(info["max"], dest))
                if abs(dest - values[key]) > 1e-6:
                    clipped.add(key)
        return base, values, clipped

    def pose(self, seconds):
        return self.frame(seconds)[1]

    async def sample(self, fps, *, cancelled=lambda: False, progress=lambda part: None):
        if not _number(fps, 1, 120):
            raise ValueError("Choose a sample rate between 1 and 120 fps.")
        n = math.ceil(self.duration * fps - 1e-9)
        ids = set().union(*(ids for row, ids in zip(self.layers, self.targets, strict=True) if not row.muted))
        for members in self.session.effect_groups.values():
            ids.update(members)
        if n >= 10_000 or (n + 1) * len(ids) > 12_000_000:
            raise ValueError("Choose a shorter motion or a lower sample rate.")
        times = tuple(i / fps for i in range(n)) + (self.duration,)
        values = {k: array("f") for k in self.session._parameters_by_id if k in ids}
        touched, clipped = set(), {}
        for i, t in enumerate(times):
            if i % 16 == 0:
                progress(i / (n + 1))
                await asyncio.sleep(0)
            if cancelled():
                raise InterruptedError
            base, pose, outside = self.frame(t)
            for key, samples in values.items():
                samples.append(pose[key])
                if abs(pose[key] - base[key]) > 1e-6:
                    touched.add(key)
            for k in outside:
                clipped[k] = clipped.get(k, 0) + 1
        progress(1.)
        return baking.finish(self.session, self.source, fps, times, values, touched, clipped)
