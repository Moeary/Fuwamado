"""Fuwamado camera tracks. Positions are in stage units, independent of pixel resolution."""
from __future__ import annotations

import json
import math
from pathlib import Path
from bisect import bisect_right
from dataclasses import dataclass, replace

from .animation_editing import AnimationEditingError, _number

# Cubic progress at equally spaced times. Splitting these handles preserves the
# exact movement when cutting a take partway through a camera move.
EASES = {"linear": (1 / 3, 2 / 3), "smooth": (0., 1.), "in": (0., 1 / 3), "out": (2 / 3, 1.)}
MAX_KEYS = 10000
EPSILON = 1e-6


def _progress(handles, t):
    a, b = handles
    return t * (3 * (1 - t) ** 2 * a + 3 * (1 - t) * t * b + t * t)


def _slope(handles, t):
    a, b = handles
    return (1 - t) ** 2 * a + 2 * (1 - t) * t * (b - a) + t * t * (1 - b)


def sub_ease(a, b, start, end):
    """Restrict cubic progress to an interval and renormalize its endpoints."""
    if a.ease == "hold" or (start == a.time and end == b.time):
        return a.ease
    u, v = ((value - a.time) / (b.time - a.time) for value in (start, end))
    span = _progress(a.handles, v) - _progress(a.handles, u)
    if span <= 1e-12:
        return "linear"
    ratio = (v - u) / span
    left = min(1., max(0., _slope(a.handles, u) * ratio))
    return left, min(1., max(left, 1 - _slope(a.handles, v) * ratio))


@dataclass(frozen=True, slots=True)
class Key:
    time: float
    zoom: float
    x: float = 0.
    y: float = 0.
    ease: str | tuple[float, float] = "smooth"

    @property
    def view(self):
        return self.zoom, self.x, self.y

    @property
    def handles(self):
        return EASES.get(self.ease) if isinstance(self.ease, str) else self.ease

    def data(self):
        return {"time": self.time, "zoom": self.zoom, "x": self.x, "y": self.y,
                "ease": list(self.ease) if isinstance(self.ease, tuple) else self.ease}

    def validate(self, duration) -> None:
        if not 0 <= _number(self.time, "camera time") <= duration:
            raise AnimationEditingError("Camera key lies outside the motion.")
        if not 0.1 <= _number(self.zoom, "zoom") <= 20 or any(abs(_number(v, "pan")) > 20 for v in (self.x, self.y)):
            raise AnimationEditingError("Camera zoom must be 10–2000% and offsets between −20 and 20.")
        if isinstance(self.ease, str) and (self.ease in EASES or self.ease == "hold"):
            return
        if not (isinstance(self.ease, tuple) and len(self.ease) == 2 and
                0 <= _number(self.ease[0], "ease") <= _number(self.ease[1], "ease") <= 1):
            raise AnimationEditingError("Unknown camera interpolation.")


@dataclass(frozen=True, slots=True)
class Track:
    keys: tuple[Key, ...] = ()
    enabled: bool = True

    def __bool__(self):
        return bool(self.keys) and self.enabled

    def data(self):
        return {"keys": [k.data() for k in self.keys], "enabled": self.enabled}

    def checked(self, duration=math.inf):
        if type(self.enabled) is not bool or len(self.keys) > MAX_KEYS:
            raise AnimationEditingError("Invalid camera track.")
        last = -1.
        for key in self.keys:
            key.validate(duration)
            if key.time <= last:
                raise AnimationEditingError("Camera keys must be in increasing order.")
            last = key.time
        return self

    @classmethod
    def read(cls, data, duration=math.inf):
        if not isinstance(data, dict) or not isinstance(data.get("keys"), list) or len(data["keys"]) > MAX_KEYS:
            raise AnimationEditingError("Invalid camera track.")
        keys = []
        for row in data["keys"]:
            if not isinstance(row, dict):
                raise AnimationEditingError("Invalid camera key.")
            ease = row.get("ease", "smooth")
            keys.append(Key(row.get("time"), row.get("zoom"), row.get("x", 0.), row.get("y", 0.),
                            tuple(ease) if isinstance(ease, list) else ease))
        return cls(tuple(keys), data.get("enabled", True)).checked(duration)

    def index(self, seconds):
        return bisect_right(self.keys, seconds, key=lambda k: k.time) - 1

    def key(self, seconds):
        index = self.index(seconds + EPSILON)
        if index >= 0 and abs(self.keys[index].time - seconds) <= EPSILON:
            return self.keys[index]
        return None

    def at(self, seconds):
        if not self.keys:
            return 1., 0., 0.
        i = self.index(seconds)
        if i < 0:
            return self.keys[0].view
        a = self.keys[i]
        if i == len(self.keys) - 1 or a.ease == "hold" or seconds <= a.time:
            return a.view
        b = self.keys[i + 1]
        amount = _progress(a.handles, (seconds - a.time) / (b.time - a.time))
        return tuple(start + (end - start) * amount for start, end in zip(a.view, b.view, strict=True))

    def change(self, seconds, new: Key | None):
        existing = self.key(seconds)
        rows = [k for k in self.keys if k is not existing]
        if new is not None:
            new.validate(math.inf)
            if any(abs(k.time - new.time) <= EPSILON for k in rows):
                raise AnimationEditingError("Another camera key already occupies this time.")
            rows.append(new)
        return Track(tuple(sorted(rows, key=lambda k: k.time)), self.enabled)

    def cut(self, start, end):
        if not 0 <= start < end:
            raise AnimationEditingError("Invalid camera interval.")
        if not self.keys:
            return self
        stamps = [start, *(k.time for k in self.keys if start < k.time < end), end]
        keys = []
        for i, t in enumerate(stamps):
            j = self.index(t)
            ease = self.keys[j].ease if j >= 0 else "hold"
            if 0 <= j < len(self.keys) - 1 and i < len(stamps) - 1 and ease != "hold":
                a, b = self.keys[j:j + 2]
                ease = sub_ease(a, b, t, stamps[i + 1])
            keys.append(Key(t - start, *self.at(t), ease))
        return Track(tuple(keys), self.enabled).checked(end - start)

    def retimed(self, scale):
        return replace(self, keys=tuple(replace(key, time=scale(key.time)) for key in self.keys))


def track(project, name):
    data = project.settings.get(name, {}).get("camera")
    return Track.read(data) if data else Track()


def store(project, name, value: Track):
    project._animation(name)
    if value.keys:
        project.settings.setdefault(name, {})["camera"] = value.data()
    elif "camera" in project.settings.get(name, {}):
        del project.settings[name]["camera"]
        if not project.settings[name]:
            del project.settings[name]


def live_cameras(project, originals, deleted):
    return live_setting(project, originals, deleted, "camera")


def live_setting(project, originals, deleted, field):
    """Map working names to final model3 slots, keeping Viewer commands in the count."""
    result = {}
    for name, slot in project.bindings.items():
        if field not in project.settings.get(name, {}):
            continue
        group, index = slot
        if slot in originals:
            index = originals[slot]
            index -= sum(g == group and j < index for g, j in deleted)
        result[f"{group}[{index}]"] = project.settings[name][field]
    return result


def restore_live(project, originals, data):
    if not isinstance(data, dict):
        return
    for name, slot in project.bindings.items():
        key = f"{slot[0]}[{originals.get(slot, slot[1])}]"
        if key in data:
            value = Track.read(data[key], project.motions[name]["Meta"]["Duration"])
            store(project, name, value)


def read_catalog(path, *, live):
    """A viewer can play saved cameras without building an editing session."""
    saved = Path(path).parent / ("lpk_live2d_editor.json" if live else "lpk_spine_editor.json")
    try:
        if not saved.is_file() or saved.stat().st_size > 32 * 1024 * 1024:
            return {}
        data = json.loads(saved.read_text(encoding="utf-8"))
        expected = "LpkUnpacker.Live2DEditor" if live else "LpkUnpacker.SpineEditor"
        if not isinstance(data, dict) or data.get("format") != expected:
            return {}
        tracks = data.get("cameras" if live else "animations")
        if not isinstance(tracks, dict):
            return {}
        result = {}
        for name, settings in tracks.items():
            if isinstance(settings, dict) and (live or "camera" in settings):
                try:
                    if shot := Track.read(settings if live else settings["camera"]):
                        result[name] = shot
                except AnimationEditingError:
                    continue  # a broken sidecar must not hide the model
        return result
    except (ValueError, OSError, RecursionError):
        return {}
