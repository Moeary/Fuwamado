"""Spine constraint setup and keyed values, normalized across the installed runtimes."""
from __future__ import annotations

from dataclasses import dataclass

from ..studio.animation_editing import AnimationEditingError, _number
from ..studio.editor_session import decode_bone_track, encode_bone_track
from . import curves, skeleton

KINDS = ("ik", "transform", "path", "physics", "slider")
LEGACY = ("rotateMix", "translateMix", "scaleMix", "shearMix")
MODERN = ("mixRotate", "mixX", "mixY", "mixScaleX", "mixScaleY", "mixShearY")
PHYSICS = ("mix", "inertia", "strength", "damping", "mass", "wind", "gravity")
FLAGS = {"bendPositive": True, "compress": False, "stretch": False}
NATIVE = dict(zip(MODERN, ("mix_rotate", "mix_x", "mix_y", "mix_scale_x", "mix_scale_y", "mix_shear_y"), strict=True))
NATIVE.update(rotateMix="mix_rotate", translateMix="mix_x", scaleMix="mix_scale_x", shearMix="mix_shear_y")


def _defaults(raw, version, *, setup=False):
    values = dict.fromkeys((*MODERN, *LEGACY), 1.)
    values.update(mix=1., softness=0., position=0., spacing=0., **FLAGS)
    if not setup:
        values["value"] = 0.
    else:
        recent = version.startswith("4.3")
        values.update(inertia=.5 if recent else 1., damping=.85 if recent else 1., strength=100.,
                      mass=1., gravity=0., wind=0., time=0.)
    values.update(raw)
    if "mixY" not in raw:
        values["mixY"] = values["mixX"]
    # The 4.3 C++ runtime defaults the keyed Y weight to 1 independently of X.
    if "mixScaleY" not in raw and (setup or not version.startswith("4.3")):
        values["mixScaleY"] = values["mixScaleX"]
    return values


@dataclass(frozen=True, slots=True)
class Binding:
    kind: str
    name: str
    property: str = ""  # sub-timeline (path, physics or slider), never a frame time

    def fields(self, version):
        if self.kind == "ik":
            return ("mix", "softness")
        if self.kind == "transform" or self.kind == "path" and self.property == "mix":
            fields = LEGACY if version.startswith("3.") else MODERN
            return fields if self.kind == "transform" else fields[:-3] if fields == MODERN else fields[:2]
        return ("value",)

    def setup(self, session):
        for row in skeleton.constraints(session.document, self.kind):
            if row["name"] == self.name and self in bindings(self.kind, row):
                return row
        raise AnimationEditingError(f"Missing {self.kind} constraint: {self.name}")

    def raw(self, motion):
        value = motion.get(self.kind, {}).get(self.name, {} if self.property else [])
        return value.get(self.property, []) if self.property else value

    def setup_values(self, session):
        version = session.project.version
        values = _defaults(self.setup(session), version, setup=True)
        fields = self.fields(version)
        if fields == ("value",):
            return {"value": values[self.property]}
        return {field: values[field] for field in (*fields, *(FLAGS if self.kind == "ik" else ()))}

    def frames(self, session, name):
        if not name:
            return []
        return self.decode(self.raw(session.project._animation(name)), session.project.version)

    def decode(self, raw, version):
        fields = self.fields(version)
        keys = []
        for source in raw:
            row = dict(source)
            if fields == ("value",):
                if self.kind == "path" and version.startswith("3."):
                    row["value"] = row.pop(self.property, 0.)
                else:
                    row.setdefault("value", 1. if self.property == "mix" or self.kind == "slider" else 0.)
            else:
                values = _defaults(source, version)
                row.update({key: values[key] for key in (*fields, *(FLAGS if self.kind == "ik" else ()))})
            keys.append(row)
        return decode_bone_track(keys, self.kind, version, fields=fields)

    def values(self, session, name, seconds, *, flags=True):
        result = self.setup_values(session)
        frames = self.frames(session, name)
        if frames and seconds >= frames[0]["time"]:
            for key in self.fields(session.project.version):
                result[key] = curves.value_at(frames, key, seconds)
            if self.kind == "ik":
                previous = next(f for f in reversed(frames) if f["time"] <= seconds)
                result.update({k: previous[k] for k in FLAGS})
        if not flags:
            return {k: v for k, v in result.items() if k not in FLAGS}
        return result

    def _check(self, values):
        for field, value in values.items():
            if field in FLAGS:
                if type(value) is not bool:
                    raise AnimationEditingError(f"Expected a switch for {field}.")
                continue
            number = _number(value, field)
            if abs(number) > 1e8 or (field == "softness" and number < 0):
                raise AnimationEditingError(f"Invalid {field} value.")
            if self.property == "mass" and number < .000001:
                raise AnimationEditingError("Mass must be positive.")

    def change_setup(self, session, updates):
        values = self.setup_values(session)
        if set(updates) - values.keys():
            raise AnimationEditingError("Unknown constraint property.")
        values.update(updates)
        self._check(values)
        if "value" in values:
            values = {self.property: values["value"]}
        session._change(lambda: self.setup(session).update(values))

    def encode(self, frames, version, duration):
        encoded = encode_bone_track(frames, self.kind, version, duration, fields=self.fields(version))
        if self.kind == "path" and self.property != "mix" and version.startswith("3."):
            for row in encoded:
                row[self.property] = row.pop("value")
        return encoded

    def prepare(self, session, name, frames):
        """Validate and encode before the shared transaction with any other tracks."""
        setup = self.setup_values(session)
        version = session.project.version
        result = []
        for key in frames:
            row = dict(key)
            if self.kind == "ik":
                for flag in FLAGS:
                    row.setdefault(flag, (result[-1] if result else setup)[flag])
            self._check({f: row.get(f) for f in setup})
            result.append(row)
        encoded = self.encode(result, version, session.duration(name))

        def apply(data):
            group = data.setdefault(self.kind, {})
            target = group.setdefault(self.name, {}) if self.property else group
            identifier = self.property or self.name
            if encoded:
                target[identifier] = encoded
            else:
                target.pop(identifier, None)
                if self.property and not target:
                    group.pop(self.name, None)
                if not group:
                    data.pop(self.kind, None)
        return apply

    def preview(self, version, frame):
        """Names in the native bridge differ from the JSON fields."""
        fields = self.fields(version)
        if fields == ("value",):
            if self.property == "mass":
                return {"mass_inverse": 1 / max(1e-6, frame["value"])}
            return {self.property: frame["value"]}
        values = {NATIVE.get(c, c): frame[c] for c in fields}
        if self.kind == "ik":
            values.update(bend=1 if frame.get("bendPositive", True) else -1, stretch=int(frame.get("stretch", False)),
                          compress=int(frame.get("compress", False)))
        return values


def bindings(kind, row):
    if kind == "slider":
        properties = ("mix",) if row.get("bone") else ("mix", "time")
    else:
        properties = {"physics": PHYSICS, "path": ("mix", "position", "spacing")}.get(kind, ("",))
    return tuple(Binding(kind, row["name"], key) for key in properties)


def all_tracks(document):
    return tuple(ref for kind in KINDS for row in skeleton.constraints(document, kind) for ref in bindings(kind, row))
