"""Multiplicative and screen colors. Local to the project, independent of Cubism motion data."""
from __future__ import annotations

import json
import math
from bisect import bisect_right
from dataclasses import dataclass, replace
from operator import attrgetter
from pathlib import Path

from . import camera
from .animation_editing import AnimationEditingError, _number

MODEL = ("model", "")
NEUTRAL = (1., 1., 1., 0., 0., 0.)
MAX_TARGETS = 4096


@dataclass(frozen=True, slots=True)
class Key:
    time: float
    value: tuple
    ease: str | tuple = "linear"

    @property
    def handles(self):
        return camera.EASES.get(self.ease) if isinstance(self.ease, str) else self.ease

    def checked(self, duration=math.inf):
        if not 0 <= _number(self.time, "time") <= duration:
            raise AnimationEditingError("Color key outside the motion.")
        if not isinstance(self.value, tuple) or len(self.value) != 6 or any(not 0 <= _number(c, "color") <= 1 for c in self.value):
            raise AnimationEditingError("Invalid multiply or screen RGB value.")
        if isinstance(self.ease, str) and (self.ease in camera.EASES or self.ease == "hold"):
            return self
        if (isinstance(self.ease, tuple) and len(self.ease) == 2 and
                0 <= _number(self.ease[0], "ease") <= _number(self.ease[1], "ease") <= 1):
            return self
        raise AnimationEditingError("Invalid color interpolation.")


@dataclass(frozen=True, slots=True)
class Strip:
    target: tuple[str, str]
    keys: tuple[Key, ...]

    def index(self, t):
        return bisect_right(self.keys, t, key=attrgetter("time")) - 1

    def at(self, t):
        i = self.index(t)
        a = self.keys[max(i, 0)]
        if i < 0 or i + 1 == len(self.keys) or a.ease == "hold":
            return a.value
        b = self.keys[i + 1]
        k = camera._progress(a.handles, (t - a.time) / (b.time - a.time))
        return tuple(x + k * (y - x) for x, y in zip(a.value, b.value, strict=True))

    def cut(self, start, end):
        times = [start, *(k.time for k in self.keys if start < k.time < end), end]
        result = []
        for i, t in enumerate(times):
            j = self.index(t)
            ease = self.keys[j].ease if j >= 0 else "hold"
            if 0 <= j < len(self.keys) - 1 and i + 1 < len(times):
                ease = camera.sub_ease(self.keys[j], self.keys[j + 1], t, times[i + 1])
            result.append(Key(t - start, self.at(t), ease))
        return Strip(self.target, tuple(result))

    def retimed(self, scale):
        return Strip(self.target, tuple(replace(k, time=scale(k.time)) for k in self.keys))


def data(rows):
    return [{"kind": kind, "id": name,
             "keys": [[key.time, list(key.value), key.ease if isinstance(key.ease, str) else list(key.ease)] for key in row.keys]}
            for row in rows for kind, name in (row.target,)]


def read(rows, duration=math.inf):
    if not isinstance(rows, list) or len(rows) > MAX_TARGETS:
        raise AnimationEditingError("Invalid palette.")
    result, total, seen = [], 0, set()
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") not in ("model", "part", "layer") or not isinstance(row.get("id"), str):
            raise AnimationEditingError("Unknown color target.")
        target = row["kind"], row["id"]
        if (not target[1]) != (target[0] == "model") or target in seen or len(target[1]) > 1024:
            raise AnimationEditingError("Missing or repeated color target.")
        seen.add(target)
        raw = row.get("keys")
        if not isinstance(raw, list) or not raw or len(raw) > camera.MAX_KEYS or total + len(raw) > 65536:
            raise AnimationEditingError("Invalid number of color keys.")
        keys = []
        for item in raw:
            if not isinstance(item, list) or len(item) != 3 or not isinstance(item[1], list):
                raise AnimationEditingError("Malformed color key.")
            t, value, ease = item
            key = Key(t, tuple(value), tuple(ease) if isinstance(ease, list) else ease).checked(duration)
            if keys and keys[-1].time >= key.time:
                raise AnimationEditingError("Duplicate or unordered color keys.")
            keys.append(key)
        result.append(Strip(target, tuple(keys)))
        total += len(keys)
    return tuple(result)


def values(base, tracks=(), seconds=0.):
    """Part overrides apply in author order, then individual ArtMeshes win."""
    rows = {item.target: item.keys[0].value for item in base}
    for item in tracks:
        rows.pop(item.target, None)
        rows[item.target] = item.at(seconds)
    return tuple((kind, key, *row) for (kind, key), row in rows.items())


def change(rows, targets, seconds, key, *, remove=False):
    incoming = dict((row.target, row) for row in rows)
    for target in targets:
        old = incoming.pop(target, None)
        keys = [k for k in old.keys if abs(k.time - seconds) > camera.EPSILON] if old and not remove else []
        if key:
            keys.append(key)
        if keys:
            incoming[target] = Strip(target, tuple(sorted(keys, key=attrgetter("time"))))
    return tuple(incoming.values())

def tracks(project, name):
    entry = project.settings.get(name, {})
    return read(entry["colors"]) if "colors" in entry else ()


def store(project, name, rows):
    if rows:
        project.settings.setdefault(name, {})["colors"] = data(rows)
    elif "colors" in project.settings.get(name, {}):
        del project.settings[name]["colors"]


def apply(session, name, base, rows):
    project = session.project
    palette = data(base)
    read(palette, 0.)
    if name:
        read(data(rows), project._animation(name)["Meta"]["Duration"])
    elif rows:
        raise AnimationEditingError("A color timeline needs a motion.")

    def operation():
        project.colors = palette
        if name:
            store(project, name, rows)

    session._record(operation)


def write(state, project, originals, deleted):
    if project.colors:
        state["colors"] = project.colors
    if shots := camera.live_setting(project, originals, deleted, "colors"):
        state["color_tracks"] = shots


def restore(project, originals, state):
    project.colors = data(read(state.get("colors", []), 0.))
    entries = state.get("color_tracks", {})
    if isinstance(entries, dict):
        for name, slot in project.bindings.items():
            key = f"{slot[0]}[{originals.get(slot, slot[1])}]"
            if key in entries:
                store(project, name, read(entries[key], project.motions[name]["Meta"]["Duration"]))


def catalog(path):
    saved = Path(path).parent / "lpk_live2d_editor.json"
    try:
        if saved.is_file() and saved.stat().st_size <= 32 * 1024 * 1024:
            doc = json.loads(saved.read_text(encoding="utf-8"))
            if isinstance(doc, dict) and doc.get("format") == "LpkUnpacker.Live2DEditor":
                base = read(doc.get("colors", []), 0.)
                entries = doc.get("color_tracks", {})
                if isinstance(entries, dict):
                    return base, {k: read(v) for k, v in entries.items()}
    except (OSError, ValueError, RecursionError):
        pass  # broken auxiliary metadata must never prevent playback
    return (), {}
