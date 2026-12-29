"""Map authored poses to track families. Keep masked channels and outside curves intact."""
from __future__ import annotations

import math

from ..core.models import LIVE2D
from ..core.pose_library import Pose
from ..studio.editor_session import BONE_FIELDS
from . import curves

# Setup-relative rotation, translation, scale and shear. Use this order for interchange.
REST = (0., 0., 0., 1., 1., 0., 0.)
INDICES = {"rotate": (0,), "translate": (1, 2), "scale": (3, 4), "shear": (5, 6),
           "translatex": (1,), "translatey": (2,), "scalex": (3,), "scaley": (4,), "shearx": (5,), "sheary": (6,)}
BEZIERS = {"smooth": [1 / 3, 0., 2 / 3, 1.], "in": [1 / 3, 0., 2 / 3, 1 / 3], "out": [1 / 3, 2 / 3, 2 / 3, 1.]}


def spine_pose(session, name, seconds):
    rows = []
    animated = session.project._animation(name).get("bones", {}) if name else {}
    for bone in session.document["bones"]:
        key = bone["name"]
        fields = list(REST)
        for channel in animated.get(key, ()):
            if channel not in INDICES:
                continue
            frames = session.get_bone_track(name, key, channel)["keyframes"]
            if frames and seconds >= frames[0]["time"]:
                # SDK timelines interpolate between ten samples of each cubic segment.
                for frame in frames:
                    if frame["interpolation"] == curves.BEZIER:
                        frame["bezier_free"] = True
                for field, i in zip(BONE_FIELDS[channel], INDICES[channel], strict=True):
                    fields[i] = curves.value_at(frames, field, seconds)
        rows.append((key, tuple(fields)))
    return Pose("", tuple(rows))


def bone_values(setup, row):
    return {"rotation": setup.get("rotation", 0.) + row[0], "x": setup.get("x", 0.) + row[1],
            "y": setup.get("y", 0.) + row[2], "scale_x": setup.get("scaleX", 1.) * row[3],
            "scale_y": setup.get("scaleY", 1.) * row[4], "shear_x": setup.get("shearX", 0.) + row[5],
            "shear_y": setup.get("shearY", 0.) + row[6]}


def mix(kind, base, target, amount, *, limits=None):
    if not 0 <= amount <= 1 or not math.isfinite(amount):
        raise ValueError("Blend must be between 0 and 1.")
    result, start = {}, dict(base.rows)
    for key, row in target.rows:
        if key not in start:
            continue
        if kind == LIVE2D:
            lo, hi = limits[key]
            row = (min(hi, max(lo, row[0])),)
        values = []
        for i, (a, b) in enumerate(zip(start[key], row, strict=True)):
            delta = b - a
            if kind != LIVE2D and i in (0, 5, 6) and abs(delta) > 180.:
                delta = (delta + 180.) % 360. - 180.
            values.append(a + delta * amount)
        result[key] = tuple(values)
    return Pose("", tuple(result.items()))


def channels(existing, first, last):
    """Never shadow an existing Spine 4.x single-axis timeline with a combined one."""
    for group in ("rotate", "translate", "scale", "shear"):
        split = group != "rotate" and (group + "x" in existing or group + "y" in existing)
        if split and group in existing:
            raise ValueError(f"Overlapping combined and split {group} tracks.")
        for channel in ((group + "x", group + "y") if split else (group,)):
            indices = INDICES[channel]
            if channel in existing or any(first[i] != REST[i] or last[i] != REST[i] for i in indices):
                fields = BONE_FIELDS[channel]
                yield channel, tuple({k: row[i] for k, i in zip(fields, indices, strict=True)} for row in (first, last))


def collisions(frames, start, end, first):
    return sum(1 for f in frames if start - curves.SAME_TIME < f["time"] < end + curves.SAME_TIME and not (
        end > start and abs(start - f["time"]) < curves.SAME_TIME and all(math.isclose(f[k], v, abs_tol=1e-6) for k, v in first.items())))


def insert(frames, start, end, first, last, easing):
    if end == start:
        return curves.put(frames, start, last)[0]
    if not end > start + 2 * curves.SAME_TIME:
        raise ValueError("Transition too short.")
    # Insert both boundaries before deleting interior keys so neighboring Bézier tangents survive.
    data, left = curves.put(frames, start, first)
    data, right = curves.put(data, end, last)
    data = data[:left + 1] + data[right:]
    if easing not in ("linear", "stepped", *BEZIERS):
        raise ValueError("Choose a transition curve.")
    data = curves.interpolate(data, left, curves.LINEAR)
    data[left]["interpolation"] = curves.BEZIER if easing in BEZIERS else easing
    if easing in BEZIERS:
        data[left]["bezier"] = {k: list(BEZIERS[easing]) for k in first}
    return data
