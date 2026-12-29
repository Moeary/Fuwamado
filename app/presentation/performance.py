"""Convert pointer samples to editable keys with a bounded error and a one-frame return."""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass

from ..core.samples import MAX_KEYS, simplify
from . import curves


def resample(samples, fps):
    """Interpolate irregularly timed pointer events onto the animation's frame clock."""
    if not 0 < fps <= 1000 or len(samples) < 2:
        raise ValueError("Record at least two samples.")
    t0, end = samples[0][0], samples[-1][0]
    if (not all(math.isfinite(t) for t, _ in samples)
            or any(a[0] >= b[0] for a, b in zip(samples, samples[1:], strict=False))
            or t0 < 0 or end - t0 < curves.SAME_TIME):
        raise ValueError("Recording times must be increasing.")
    count = math.ceil((end - t0) * fps)
    if count > 120_000:
        raise ValueError("Use a shorter interval or a lower frame rate.")
    result = []
    i = 0
    for n in range(count):
        t = t0 + n / fps
        if t > end - curves.SAME_TIME and n:
            break
        while samples[i + 1][0] < t:
            i += 1
        (ta, a), (tb, b) = samples[i:i + 2]
        u = (t - ta) / (tb - ta)
        result.append((t, {k: v + (b[k] - v) * u for k, v in a.items()}))
    result.append(samples[-1])
    return result


def _filter(values, radius: int):
    if not radius:
        return values
    result = []
    for i, value in enumerate(values):
        r = min(radius, i, len(values) - i - 1)
        total = value * (r + 1)
        for j in range(1, r + 1):
            total += (values[i - j] + values[i + j]) * (r + 1 - j)
        result.append(total / (r + 1) ** 2)
    return result


@dataclass(frozen=True)
class Lane:
    """One parameter or one Spine track. Both axes of a translation share key times."""
    track: object
    frames: list
    samples: list
    rest: dict
    spine: bool = False

    @property
    def start(self):
        return self.samples[0]["time"]

    @property
    def end(self):
        return self.samples[-1]["time"]

    @property
    def overlaps(self):
        return sum(self.start - 1e-6 <= f["time"] <= self.end + 1e-6 for f in self.frames)

    def keys(self, smoothing=0, tolerance=.002):
        if not 0 <= smoothing <= 12 or not 0 <= tolerance <= .1:
            raise ValueError("Invalid smoothing or tolerance.")
        times = [s["time"] for s in self.samples]
        channels = {}
        chosen = set()
        for field in self.track.channels:
            values = _filter([s[field] for s in self.samples], smoothing)
            # Use the actual stroke range for a bone, the model range for a parameter.
            if self.track.limits:
                low, high = self.track.limits
                values = [min(high, max(low, x)) for x in values]
                span = high - low
            else:
                span = max(values) - min(values)
            channels[field] = values
            if tolerance:
                points = list(zip(times, values, strict=True))
                chosen.update(t for t, _ in simplify(points, span * tolerance))
            else:
                chosen.update(times)
        if len(chosen) > MAX_KEYS:
            raise ValueError("Too many keys. Increase the tolerance or shorten the recording.")
        return [{"time": t, "interpolation": curves.LINEAR, **{key: v[i] for key, v in channels.items()}}
                for i, t in enumerate(times) if t in chosen]

    def merge(self, keys, duration, fps, *, replace=False, recover=True):
        """Preserve other keys. Optionally rejoin the old trajectory one frame to either side."""
        if self.overlaps and not replace:
            raise ValueError("Recording would replace existing keys.")
        if not keys or self.start < 0 or self.end > duration:
            raise ValueError("Recording is outside the motion.")
        frames = copy.deepcopy(self.frames)
        if recover:
            for t in (max(0., self.start - 1 / fps), min(duration, self.end + 1 / fps)):
                inside = self.start - curves.SAME_TIME < t < self.end + curves.SAME_TIME
                if inside or curves.index_at(frames, t) is not None:
                    continue
                if self.frames and (not self.spine or self.frames[0]["time"] <= t):
                    values = {field: curves.value_at(self.frames, field, t) for field in self.track.channels}
                else:
                    values = self.rest
                frames, i = curves.put(frames, t, values, exact=True)
                if self.spine and self.frames and self.end < t < self.frames[0]["time"]:
                    frames[i]["interpolation"] = curves.STEPPED
        before = [f for f in frames if f["time"] < self.start - 1e-6]
        after = [f for f in frames if f["time"] > self.end + 1e-6]
        if before:
            for k in ("bezier", "bezier_value_scale", "bezier_free"):
                before[-1].pop(k, None)
            before[-1]["interpolation"] = curves.LINEAR
        return [*before, *keys, *after]
