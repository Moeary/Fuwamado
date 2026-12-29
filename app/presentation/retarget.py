"""Sample editable numeric motion channels between different rigs and engine families."""
from __future__ import annotations

import bisect
import math
import unicodedata
from dataclasses import dataclass, replace

from ..core import motion_files, recipes, spine_motion
from ..core.models import LIVE2D, SPINE
from ..core.motion_edit import Timing
from ..core.samples import simplify
from ..studio.animation_editing import AnimationEditingError, _motion_meta, _number
from ..studio.editor_session import BONE_FIELDS, decode_bone_track, encode_bone_track
from ..studio.live2d_editor_session import decode_curve, encode_curve
from ..studio.spine_preview import spine_version_family
from . import curves
from .pose_apply import INDICES, REST

FORMAT = "Fuwamado.MotionMap"
FIELDS = ("rotation", "x", "y", "scaleX", "scaleY", "shearX", "shearY")
MAX_CHANNELS = 4096
MAX_FRAMES = 10_000
MAX_VALUES = 1_000_000


@dataclass(frozen=True)
class Address:
    name: str
    axis: str

    def check(self):
        if (not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 512 or "\x00" in self.name or
                self.axis not in (*FIELDS, "Parameter", "Model", "PartOpacity")):
            raise AnimationEditingError("Invalid motion channel.")
        return self

    def canonical(self):
        name = unicodedata.normalize("NFKC", self.name).casefold()
        return "".join(k for k in name if k.isalnum()), self.axis


@dataclass(frozen=True)
class Signal:
    key: Address
    frames: list
    field: str
    times: tuple
    rest: float | None = None

    @property
    def span(self):
        values = [row[self.field] for row in self.frames]
        return min(values), max(values)

    def at(self, time):
        i = bisect.bisect_right(self.times, time + 1e-9) - 1
        if i < 0:
            return self.rest if self.rest is not None else self.frames[0][self.field]
        return curves.value_at(self.frames[i:i + 2], self.field, time)


def source(clip):
    clip.settings.validate()
    result = {}

    def add(key, frames, field, rest=None):
        key.check()
        if key in result:
            raise AnimationEditingError("Overlapping numeric channels in the source.")
        if len(result) >= MAX_CHANNELS:
            raise AnimationEditingError("Too many numeric channels.")
        result[key] = Signal(key, frames, field, tuple(f["time"] for f in frames), rest)

    if clip.family == LIVE2D:
        for c in clip.motion["Curves"]:
            frames = decode_curve(c["Segments"], restricted=clip.motion["Meta"].get("AreBeziersRestricted", False))
            add(Address(c["Id"], c["Target"]), frames, "value")
    else:
        if clip.family not in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            raise AnimationEditingError("Source Spine skeleton must be 3.8 or 4.0–4.3.")
        bones = spine_motion._object(clip.motion.get("bones", {}), "bone tracks")
        for bone, tracks in bones.items():
            for group, raw in spine_motion._object(tracks, "bone channels").items():
                if group not in INDICES:
                    continue
                for _ in spine_motion._keys(raw, clip.family.startswith("4."), channels=len(INDICES[group])):
                    pass
                frames = decode_bone_track(raw, group, clip.family + ".0")
                for f in frames:
                    if f.get("interpolation") == curves.BEZIER:
                        f["bezier_free"] = True
                for field, axis in zip(BONE_FIELDS[group], INDICES[group], strict=True):
                    add(Address(bone, FIELDS[axis]), frames, field, REST[axis])
    if not result:
        raise AnimationEditingError("No numeric tracks to transfer.")
    return result


@dataclass(frozen=True)
class Rig:
    kind: str
    version: str
    targets: dict[Address, tuple[float, float] | None]

    @classmethod
    def read(cls, session):
        if session.project.kind == LIVE2D:
            return cls(LIVE2D, "", {Address(p["id"], "Parameter"): (p["min"], p["max"]) for p in session.parameters})
        return cls(SPINE, session.project.version,
                   {Address(b["name"], axis): None for b in session.document["bones"] for axis in FIELDS})


@dataclass(frozen=True)
class Link:
    target: Address
    gain: float = 1.
    bias: float = 0.

    def check(self):
        self.target.check()
        if abs(_number(self.gain, "gain")) > 1e6 or abs(_number(self.bias, "offset")) > 1e6:
            raise AnimationEditingError("Invalid motion scale or offset.")
        return self

    def invert(self, limits):
        # Reflect about the midpoint of a bounded parameter, including asymmetric eyelids.
        total = sum(limits) if limits else (2. if self.target.axis in ("scaleX", "scaleY") else 0.)
        return replace(self, gain=-self.gain, bias=total - self.bias).check()

    def fit(self, values, limits):
        lo, hi = min(values), max(values)
        if hi - lo < 1e-7 or not limits:
            raise AnimationEditingError("Fit needs a varying source and a bounded target.")
        first, last = limits[::-1] if self.gain < 0 else limits
        gain = (last - first) / (hi - lo)
        return Link(self.target, gain, first - gain * lo).check()

    def map(self, value, limits):
        output = value * self.gain + self.bias
        if not math.isfinite(output) or abs(output) > 1e7:
            raise AnimationEditingError("Mapped value exceeds supported range.")
        return min(limits[1], max(limits[0], output)) if limits else output


def matching(signals, rig, *, normalize=False):
    """Suggest only exact names, or a unique normalized name on the same channel."""
    result = {key: Link(key) for key in signals if key in rig.targets}
    if normalize:
        chosen = set(result)
        names = {}
        for key in rig.targets:
            names.setdefault(key.canonical(), []).append(key)
        for key in signals:
            matches = names.get(key.canonical(), ())
            if key not in result and len(matches) == 1 and matches[0] not in chosen and key.canonical()[0]:
                result[key] = Link(matches[0])
                chosen.add(matches[0])
    return result


def save(path, links):
    rows = [{"from": [k.name, k.axis], "to": [v.target.name, v.target.axis], "gain": v.gain, "offset": v.bias}
            for k, v in links.items()]
    recipes.save(path, {"format": FORMAT, "version": 1, "links": rows})


def load(path, signals, rig):
    try:
        data = recipes.read(path)
        if (data["format"] != FORMAT or data["version"] != 1 or not isinstance(data["links"], list)
                or len(data["links"]) > MAX_CHANNELS):
            raise AnimationEditingError("Invalid motion map.")
        result, used, seen = {}, set(), set()
        for row in data["links"]:
            if not isinstance(row["from"], list) or not isinstance(row["to"], list):
                raise AnimationEditingError("Invalid channel.")
            src = Address(*row["from"]).check()
            dest = Link(Address(*row["to"]), row["gain"], row["offset"]).check()
            if src in seen or dest.target in used:
                raise AnimationEditingError("Duplicate motion map entry.")
            seen.add(src)
            used.add(dest.target)
            if src in signals and dest.target in rig.targets:
                result[src] = dest
        return result, len(seen) - len(result)
    except (KeyError, TypeError, RecursionError, OverflowError) as exc:
        raise AnimationEditingError("Invalid motion map.") from exc


def times(duration, fps):
    if not 1 <= fps <= 240 or not 0 < duration <= (MAX_FRAMES - 1) / fps:
        raise AnimationEditingError("Choose 1–240 fps and up to 10,000 samples.")
    return tuple(i / fps for i in range(max(1, math.ceil(duration * fps - 1e-8)))) + (duration,)


def schedule(duration, fps, samples=None):
    if samples is None:
        return times(duration, fps)
    if (not 1 <= fps <= 240 or not 2 <= len(samples) <= MAX_FRAMES or samples[0] != 0. or samples[-1] != duration or
            any(not math.isfinite(t) or t - samples[i - 1] < curves.SAME_TIME - 1e-10
                for i, t in enumerate(samples) if i)):
        raise AnimationEditingError("Choose a fixed FPS or fewer source rows at least 0.1 ms apart.")
    return samples


def transfer(clip, signals, rig, links, fps, *, tolerance=0., samples=None):
    """No asset references, events, or non-numeric model metadata cross to the target."""
    if not 0 <= tolerance <= .25:
        raise AnimationEditingError("Choose a relative error of 0 to 25%.")
    settings = replace(clip.settings, fps=fps)
    settings.validate()
    clock = schedule(settings.duration, fps, samples)
    if not links or len(links) * len(clock) > MAX_VALUES:
        raise AnimationEditingError("Choose channels and at most 1,000,000 numeric samples.")
    output = {}
    for key, link in links.items():
        link.check()
        target = link.target
        if key not in signals or target not in rig.targets:
            raise AnimationEditingError("Invalid source or destination channel.")
        if target in output:
            raise AnimationEditingError(f"Connect only one source to {target.name} / {target.axis}.")
        signal = signals[key]
        output[target] = tuple(link.map(signal.at(t), rig.targets[target]) for t in clock)
    return _encode(clip.name, rig, settings, clock, output, tolerance)


def _retained(clock, series, tolerance=0.):
    # Simplify only genuinely redundant samples. Preserve every independently moving axis.
    times = set()
    for values in series:
        # An axis refined by another axis's knots can deviate by up to twice the initial error.
        limit = max(1e-7, tolerance * (max(values) - min(values))) / (2 if len(series) > 1 else 1)
        times.update(t for t, _ in simplify(list(zip(clock, values, strict=True)), limit))
    return [i for i, t in enumerate(clock) if t in times]


def _encode(name, rig, settings: Timing, clock, output, tolerance=0.):
    duration = settings.duration
    if rig.kind == LIVE2D:
        motion = {"Version": 3, "Meta": {"Duration": duration, "Fps": settings.fps, "Loop": settings.loop,
                  "AreBeziersRestricted": True}, "Curves": [], "UserData": []}
        for target, series in output.items():
            low, high = rig.targets[target]
            keys = [{"time": clock[i], "value": series[i]} for i in _retained(clock, (series,), tolerance)]
            segments = encode_curve(keys, duration, {"min": low, "max": high})
            motion["Curves"].append({"Target": "Parameter", "Id": target.name, "Segments": segments})
        _motion_meta(motion)
        return motion_files.Clip(name, LIVE2D, motion, settings, {})
    bones = {}
    for name_ in dict.fromkeys(t.name for t in output):
        channels = bones[name_] = {}
        for channel in ("rotate", "translate", "scale", "shear"):
            axes = INDICES[channel]
            tracks = [output.get(Address(name_, FIELDS[i])) for i in axes]
            if not any(tracks):
                continue
            frames = []
            for i in _retained(clock, [v for v in tracks if v], tolerance):
                row = {"time": clock[i]}
                for field, j, data in zip(BONE_FIELDS[channel], axes, tracks, strict=True):
                    row[field] = data[i] if data else REST[j]
                frames.append(row)
            channels[channel] = encode_bone_track(frames, channel, rig.version, duration)
    return motion_files.Clip(name, spine_version_family(rig.version), {"bones": bones}, settings, {})
