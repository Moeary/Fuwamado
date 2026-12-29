"""Sample the editor export path and write the resulting Cubism pose as a separate motion."""
from __future__ import annotations

import copy
import math
from array import array
from contextlib import aclosing
from dataclasses import dataclass

from ..core.animation_render import ExportOptions
from ..core.samples import simplify
from ..studio.animation_editing import AnimationEditingError, _motion_meta
from ..studio.live2d_editor_session import encode_curve


@dataclass(frozen=True)
class Bake:
    source: str
    fps: float
    times: tuple[float, ...]
    values: dict[str, array]
    clipped: int
    flattened: tuple[str, ...]

    def curves(self, session, tolerance):
        if not math.isfinite(tolerance) or not 0 <= tolerance <= .1:
            raise ValueError("Invalid simplification tolerance.")
        result = {}
        count = 0
        for key, values in self.values.items():
            info = session._parameters_by_id[key]
            points = list(zip(self.times, values, strict=True))
            if tolerance:
                points = simplify(points, (info["max"] - info["min"]) * tolerance)
            count += len(points)
            if count > 250_000:
                raise AnimationEditingError("Too many baked keys. Increase the tolerance or lower the sample rate.")
            result[key] = [{"time": t, "value": min(info["max"], max(info["min"], v))} for t, v in points]
        return result

    def motion(self, session, tracks):
        """Keep untouched curves, per-curve fades, notes and metadata."""
        project = session.project
        data = copy.deepcopy(project._animation(self.source)) if self.source else {
            "Version": 3, "Meta": {"Duration": self.times[-1], "Loop": True, "AreBeziersRestricted": True},
            "Curves": []}
        data["Meta"]["Fps"] = self.fps
        duration = data["Meta"]["Duration"]
        data["Curves"] = [c for c in data["Curves"] if not (c["Target"] == "Model" and c["Id"] in self.flattened)]
        direct = {c["Id"]: c for c in data["Curves"] if c["Target"] == "Parameter"}
        if tracks.keys() != self.values.keys():
            raise AnimationEditingError("Baked parameter selection is incomplete.")
        for identifier, keys in tracks.items():
            if identifier not in direct:
                row = direct[identifier] = {"Target": "Parameter", "Id": identifier}
                data["Curves"].append(row)
            direct[identifier]["Segments"] = encode_curve(keys, duration, session._parameters_by_id[identifier])
        _motion_meta(data)
        return data

    def commit(self, session, name, tracks):
        project = session.project
        if name in session.original_document["FileReferences"].get("Motions", {}):
            raise AnimationEditingError(f"Motion group already exists: {name}")
        motion = self.motion(session, tracks)

        def apply():
            if self.source:
                project.clone_animation(self.source, name)
                entry = session._motion_entry(self.source)
            else:
                project.create_animation(name, duration=self.times[-1], loop=True, fps=self.fps)
                entry = {}
            project.motions[name] = motion
            project.settings[name]["fps"] = self.fps
            session._motion_entry(name, create=True).update(
                {k: copy.deepcopy(v) for k, v in entry.items() if k not in ("File", "Name")})
        session._record(apply)


async def sample(doc, name, *, fps, manual, cancelled=lambda: False, progress=lambda part: None):
    if not 1 <= fps <= 120:
        raise AnimationEditingError("Choose a sample rate between 1 and 120 fps.")
    session = doc.session
    options = ExportOptions("png", 64, 64, fps=fps, end=doc.duration(name), include_manual=manual)
    if options.frames * max(1, len(doc.limits)) > 12_000_000:
        raise AnimationEditingError("Choose a shorter motion or a lower sample rate.")
    samples = tuple(options.timeline())
    values = {k: array("f") for k in doc.limits}
    touched, times = set(), []
    clipped = {}
    held = doc.active_values() if manual else {}

    def capture(t, state):
        base = session.pose_at(name, t)
        rendered = state.get("values") or {**base, **held}
        times.append(t)
        for key, (low, high) in doc.limits.items():
            value = rendered.get(key, base[key])
            if not math.isfinite(value):
                raise AnimationEditingError(f"Invalid rendered value: {key}")
            if abs(value - base[key]) > max(1e-6, 1e-6 * (high - low)):
                touched.add(key)
            if not low - 1e-6 <= value <= high + 1e-6:
                clipped[key] = clipped.get(key, 0) + 1
            values[key].append(min(high, max(low, value)))

    stream = await doc.export_animation(None, options, keep_view=False, samples=samples, motion_name=name,
                                        observe=capture, cancelled=cancelled, progress=progress)
    async with aclosing(stream):
        async for _ in stream:
            if cancelled():
                raise InterruptedError
            progress(.4 + .6 * len(times) / (1 + len(samples)))
    if cancelled():
        raise InterruptedError
    progress(1.)
    return finish(session, name, fps, times, values, touched, clipped)


def finish(session, name, fps, times, values, touched, clipped):
    # Flatten a group only when a changed output would otherwise receive its
    # blink or lip amount twice. Every member then needs its own sampled track.
    model = set(session.motion_index(name).tracks.get("Model", ())) if name else set()
    flattened = set()
    while True:
        extra = {k for k in model - flattened if touched.intersection(session.effect_groups.get(k, ()))}
        if not extra:
            break
        for key in extra:
            touched.update(session.effect_groups[key])
        flattened.update(extra)
    return Bake(name, fps, tuple(times), {k: v for k, v in values.items() if k in touched},
                sum(clipped.get(k, 0) for k in touched), tuple(sorted(flattened)))
