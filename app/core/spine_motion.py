"""Validate a detached Spine animation against the destination rig before handing it to a runtime."""
from __future__ import annotations

import re

from ..studio.animation_editing import AnimationEditingError, _number, _validate_spine_timelines
from ..studio.editor_session import BONE_FIELDS
from ..studio.spine_sequence import frames as sequence_frames
from .motion_edit import check_event
from .spine_geometry import Attachment
from .spine_geometry import skins as skin_table


def _object(value, label):
    if not isinstance(value, dict):
        raise AnimationEditingError(f"Invalid Spine {label}.")
    return value


def _keys(frames, modern: bool, *, channels=None, simultaneous=False):
    if not isinstance(frames, list) or not frames:
        raise AnimationEditingError("Missing Spine keyframes.")
    last = -1.0
    for frame in frames:
        _object(frame, "keyframe")
        seconds = _number(frame.get("time", 0), "time")
        if seconds < 0 or seconds < last or (not simultaneous and seconds == last):
            raise AnimationEditingError("Spine keys must follow timeline order.")
        last = seconds
        curve = frame.get("curve")
        if channels == 0 and "curve" in frame:
            raise AnimationEditingError("A discrete Spine key cannot have curve handles.")
        if curve not in (None, "stepped"):
            if isinstance(curve, list):
                size = 4 * (channels if modern and channels else 1)
                if not curve or len(curve) % 4 or (channels and len(curve) != size):
                    raise AnimationEditingError("Invalid number of Spine curve handles.")
                for coordinate in curve:
                    _number(coordinate, "Bezier control")
            elif not modern:
                for key in ("curve", "c2", "c3", "c4"):
                    _number(frame.get(key, 0), key)
            else:
                raise AnimationEditingError("Expected per-channel Spine curve handles.")
        for field, value in frame.items():
            if field in ("time", "curve", "offsets", "vertices", "name", "mode", "color", "light", "dark", "string",
                         "bendPositive", "compress", "stretch", "uniform", "inherit"):
                continue
            _number(value, field)
        yield frame


def _deform_limit(attachment):
    # A weighted mesh provides an x/y pair for each influence, an unweighted mesh per vertex.
    vertices = attachment.get("vertices", [])
    length = len(attachment.get("uvs", [])) or 2 * attachment.get("vertexCount", 0)
    if not length or length == len(vertices):
        return len(vertices)
    cursor = total = 0
    while cursor < len(vertices):
        amount = vertices[cursor]
        if type(amount) not in (int, float) or amount < 0 or int(amount) != amount:
            raise AnimationEditingError("Invalid Spine mesh weights.")
        amount = int(amount)
        cursor += 1 + amount * 4
        total += amount * 2
    return total


def _attachment_keys(skins, motion, modern):
    for kind in ("attachments", "deform"):
        for skin, slots in _object(motion.get(kind, {}), kind).items():
            for slot, names in _object(slots, "deform slots").items():
                for name, data in _object(names, "deform attachments").items():
                    target = skins.get(skin, {}).get(slot, {}).get(name)
                    if not isinstance(target, dict):
                        raise AnimationEditingError(f"Unknown Spine deform attachment: {skin}/{slot}/{name}")
                    tracks = {"deform": data} if kind == "deform" else _object(data, kind)
                    for channel, frames in tracks.items():
                        if channel not in ("deform", "sequence"):
                            raise AnimationEditingError(f"Unknown attachment timeline: {channel}")
                        if channel == "sequence" and "sequence" not in target:
                            raise AnimationEditingError(f"Missing sequence: {name}")
                        source, _ = Attachment(skin, slot, name).sources(skins)
                        limit = _deform_limit(source.data(skins))
                        if channel == "sequence":
                            count = _object(target["sequence"], "sequence").get("count")
                            sequence_frames(list(_keys(frames, modern, channels=0)), count)
                            continue
                        for key in _keys(frames, modern, channels=1):
                            offset, points = key.get("offset", 0), key.get("vertices", [])
                            if (not isinstance(points, list) or type(offset) is not int or offset < 0 or not limit
                                    or offset + len(points) > limit):
                                raise AnimationEditingError(f"Deform keys do not fit the mesh: {skin}/{slot}/{name}")
                            for coordinate in points:
                                _number(coordinate, "vertex")


def _slot_keys(document, motion, modern):
    skins = skin_table(document)
    color_fields = {"color": (4, {"color": 8}), "rgba": (4, {"color": 8}), "rgb": (3, {"color": 6}),
                    "twoColor": (7, {"light": 8, "dark": 6}), "rgba2": (7, {"light": 8, "dark": 6}),
                    "rgb2": (6, {"light": 6, "dark": 6}), "alpha": (1, {})}
    for slot, actions in motion.get("slots", {}).items():
        for channel, frames in _object(actions, "slot timeline").items():
            if channel == "attachment":
                for key in _keys(frames, modern, channels=0):
                    name = key.get("name")
                    if name is not None and (not isinstance(name, str) or not any(name in s.get(slot, {}) for s in skins.values())):
                        raise AnimationEditingError(f"Unknown Spine attachment: {slot}/{name}")
                continue
            if channel not in color_fields or modern == (channel in ("color", "twoColor")):
                raise AnimationEditingError(f"Unknown Spine slot timeline: {slot}/{channel}")
            channels, fields = color_fields[channel]
            for key in _keys(frames, modern, channels=channels):
                for field, size in fields.items():
                    if not isinstance(key.get(field), str) or not re.fullmatch(rf"[0-9a-fA-F]{{{size}}}", key[field]):
                        raise AnimationEditingError(f"Invalid Spine slot color: {slot}/{channel}")
    _attachment_keys(skins, motion, modern)


def _constraints(document, motion, modern):
    counts = {
        "ik": {"": 2}, "transform": {"": 6 if modern else 4},
        "path": {"position": 1, "spacing": 1, "mix": 3 if modern else 2},
        "physics": {**dict.fromkeys(("inertia", "strength", "damping", "mass", "wind", "gravity", "mix"), 1),
                    "reset": 0},
        "slider": {"time": 1, "mix": 1},
    }
    for kind, sizes in counts.items():
        valid = {c["name"] for c in document.get(kind, ())}
        valid.update(c["name"] for c in document.get("constraints", ()) if c.get("type") == kind)
        for name, action in _object(motion.get(kind, {}), kind).items():
            if name not in valid and not (kind == "physics" and name == ""):
                raise AnimationEditingError(f"Unknown Spine constraint: {kind}/{name}")
            tracks = {"": action} if kind in ("ik", "transform") else _object(action, kind)
            for prop, frames in tracks.items():
                if prop not in sizes:
                    raise AnimationEditingError(f"Unknown Spine constraint channel: {kind}/{name}/{prop}")
                for key in _keys(frames, modern, channels=sizes[prop]):
                    if kind == "ik" and any(type(key[flag]) is not bool for flag in ("stretch", "compress", "bendPositive")
                                            if flag in key):
                        raise AnimationEditingError("Spine IK switches must be booleans.")
                    if prop == "mass" and key.get("value", 0) <= 0:
                        raise AnimationEditingError("Spine physics mass must be positive.")


def validate(project, motion: dict, definitions: dict) -> dict:
    """Return new, inert event defaults. Existing definitions and audio paths stay local."""
    document = project.document
    modern = project.version.startswith("4.")
    _validate_spine_timelines({**document, "animations": {"import": motion}}, project.version)
    allowed = {"bones", "slots", "ik", "transform", "path", "events", "drawOrder", "draworder",
               "deform" if project.version.startswith(("3.", "4.0.")) else "attachments"}
    if project.version.startswith(("4.2.", "4.3.")):
        allowed.add("physics")
    if project.version.startswith("4.3."):
        allowed.update(("slider", "drawOrderFolder", "color"))
        if "color" in motion and (not isinstance(motion["color"], str) or not re.fullmatch("[0-9A-Fa-f]{8}", motion["color"])):
            raise AnimationEditingError("Invalid Spine animation color.")
    if extra := set(motion) - allowed:
        raise AnimationEditingError(f"Unsupported Spine timelines: {', '.join(sorted(extra))}")
    for channels in motion.get("bones", {}).values():
        for channel, frames in channels.items():
            for _ in _keys(frames, modern, channels=len(BONE_FIELDS.get(channel, ()))):
                pass
    _slot_keys(document, motion, modern)
    _constraints(document, motion, modern)
    additions = {}
    if motion.get("events") != [] and "events" in motion:
        for row in _keys(motion["events"], modern, simultaneous=True, channels=0):
            name = row.get("name")
            if not isinstance(name, str) or not name.strip() or "\0" in name:
                raise AnimationEditingError("Invalid Spine event name.")
            check_event(row)
            if name not in document.get("events", {}):
                definition = _object(definitions.get(name, {}), "event definition")
                if definition.get("audio"):
                    raise AnimationEditingError(f"The destination has no local audio event named {name}.")
                check_event(definition)
                additions[name] = {k: v for k, v in definition.items() if k in ("int", "float", "string")}
    return additions
