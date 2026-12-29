"""Key and reshape a Spine mesh without disturbing topology, source weights or unrelated tracks."""
from __future__ import annotations

import copy
from dataclasses import dataclass

from ..core.spine_geometry import Attachment, Surface, skins
from ..studio.animation_editing import AnimationEditingError, _number
from ..studio.editor_session import clone_json
from . import spine_attachments

EPSILON = 1e-6


def timeline(session, animation, reference, kind="deform"):
    if not animation:
        return []
    rows = session.project._animation(animation)
    for field in reference.path(session.project.version, kind):
        if not isinstance(rows, dict):
            raise AnimationEditingError("Invalid attachment timeline.")
        rows = rows.get(field, {})
    return rows or []


def _assign(motion, path, values):
    target = motion
    ancestors = []
    for key in path[:-1]:
        ancestors.append((target, key))
        target = target.setdefault(key, {})
    if values:
        target[path[-1]] = values
    else:
        target.pop(path[-1], None)
        for parent, key in reversed(ancestors):
            if parent[key]:
                break
            del parent[key]


@dataclass(frozen=True)
class Change:
    target: Attachment
    animation: str
    version: str
    values: list
    kind: str = "deform"

    def apply(self, document):
        if self.animation:
            _assign(document["animations"][self.animation], self.target.path(self.version, self.kind), self.values)
        else:
            self.target.data(skins(document))["vertices"] = self.values

    def preview(self, session):
        draft = clone_json(session.document)
        self.apply(draft)
        return draft

    def commit(self, session):
        def apply():
            self.apply(session.document)
            if self.animation:
                session.project.modified.add(self.animation)
        session._change(apply)


def _set_curve(keys, i, style, version):
    key = keys[i]
    for field in spine_attachments._HANDLES:
        key.pop(field, None)
    if i + 1 >= len(keys):
        return
    if style == "stepped":
        key["curve"] = "stepped"
    elif style == "smooth":
        a, b = key.get("time", 0.), keys[i + 1]["time"]
        if version.startswith("3."):
            key.update(curve=1 / 3, c2=0., c3=2 / 3, c4=1.)
        else:
            key["curve"] = [a + (b - a) / 3, 0., b - (b - a) / 3, 1.]
    elif style != "linear":
        raise AnimationEditingError("Unknown mesh interpolation.")


def _dense(key, size):
    start = key.get("offset", 0)
    raw = key.get("vertices", [])
    if type(start) is not int or not isinstance(raw, list) or start < 0 or start + len(raw) > size:
        raise AnimationEditingError("Invalid mesh deformation range.")
    values = [0.] * size
    values[start:start + len(raw)] = [_number(v, "deform") for v in raw]
    return values


def _pack(key, values):
    key.pop("offset", None)
    key.pop("vertices", None)
    live = [i for i, value in enumerate(values) if abs(value) > 1e-10]
    if live:
        if live[0]:
            key["offset"] = live[0]
        key["vertices"] = values[live[0]:live[-1] + 1]


def edit(session, surface: Surface, animation, seconds, *, moves=None, reset=(), remove=False, interpolation=""):
    version = session.project.version
    if not animation:
        if not moves or reset or remove or interpolation:
            raise AnimationEditingError("Select a motion to edit deformation keys.")
        original = surface.source.data(skins(session.document))["vertices"]
        values = list(original)
        coordinates = {x for vertex in surface.vertices for item in vertex for x in (item.position, item.position + 1)}
        for i, delta in moves.items():
            if i not in coordinates:
                raise AnimationEditingError("Invalid setup mesh coordinate.")
            values[i] = _number(values[i] + delta, "vertex")
        return Change(surface.source, "", version, values)
    if not 0 <= _number(seconds, "time") <= session.duration(animation):
        raise AnimationEditingError("Deformation key is outside the motion.")
    keys = copy.deepcopy(timeline(session, animation, surface.timeline))
    i = next((n for n, k in enumerate(keys) if abs(k.get("time", 0.) - seconds) <= EPSILON), None)
    if remove:
        if i is None:
            raise AnimationEditingError("No deformation key at this time.")
        if i and i + 1 < len(keys) and isinstance(keys[i - 1].get("curve"), list) and version.startswith("4."):
            # Preserve normalized timing of the newly lengthened left segment.
            a = keys[i - 1].get("time", 0.)
            scale = (keys[i + 1]["time"] - a) / (keys[i]["time"] - a)
            for j in (0, 2):
                curve = keys[i - 1]["curve"]
                curve[j] = a + (curve[j] - a) * scale
        del keys[i]
        if keys:
            _set_curve(keys, len(keys) - 1, "linear", version)
    else:
        if i is None:
            if not keys or seconds < keys[0].get("time", 0.):
                keys.insert(0, {"time": seconds})
                i = 0
            elif seconds > keys[-1].get("time", 0.):
                keys.append(dict(keys[-1], time=seconds))
                i = len(keys) - 1
            else:
                spine_attachments.split_deform(keys, seconds, version, native=True)
                i = next(n for n, k in enumerate(keys) if k.get("time", 0.) == seconds)
        values = _dense(keys[i], surface.size)
        for index in reset:
            if not 0 <= index < len(surface.vertices):
                raise AnimationEditingError("Unknown mesh vertex.")
            for item in surface.vertices[index]:
                values[item.offset:item.offset + 2] = (0., 0.)
        for j, delta in (moves or {}).items():
            if not 0 <= j < len(values):
                raise AnimationEditingError("Unknown mesh offset.")
            values[j] = _number(values[j] + delta, "deform")
        _pack(keys[i], values)
        if interpolation:
            _set_curve(keys, i, interpolation, version)
    return Change(surface.timeline, animation, version, keys)


def displacement(points, selected, dx, dy, radius):
    """Smooth radial falloff in logical screen pixels. Selected vertices move rigidly."""
    if not selected:
        return {}
    result = {}
    for index, (x, y) in enumerate(points):
        weight = 1.
        if index not in selected:
            if radius <= 0.:
                continue
            distance2 = min((x - points[i][0]) ** 2 + (y - points[i][1]) ** 2 for i in selected)
            if distance2 >= radius ** 2:
                continue
            t = 1 - distance2 ** .5 / radius
            weight = t * t * (3 - 2 * t)
        result[index] = (weight * dx, weight * dy)
    return result
