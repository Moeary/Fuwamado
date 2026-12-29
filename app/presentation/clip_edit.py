"""Extract an editable take from a playback range. Preserve the source and its untouched tracks."""
from __future__ import annotations

import copy
import math

from ..core.motion_edit import _commit, timing
from ..studio import camera, live2d_colors
from ..studio.animation_editing import AnimationEditingError, _motion_meta, _name, _number
from ..studio.editor_session import BONE_FIELDS, decode_bone_track, encode_bone_track
from ..studio.live2d_editor_session import decode_curve, encode_curve
from . import curves, slot_colors, spine_attachments
from .spine_constraints import FLAGS, KINDS, Binding


def _slice(frames, fields, start, end, *, cubism=False, sample=False):
    """Work on newly decoded keys. Spine leaves the setup value until the first key."""
    if not frames:
        return []
    if end < frames[0]["time"]:
        return [dict(frames[0], time=0.)] if cubism else []
    if start >= frames[-1]["time"]:
        return [dict(frames[-1], time=0.)]
    # Only sample segments crossed by a boundary. Interior handles remain editable.
    if sample or any(f.get("bezier_free") for f in frames):
        expanded = []
        for first, last in zip(frames, frames[1:], strict=False):
            subdivide = first.get("bezier_free") or (sample and first.get("interpolation") == curves.BEZIER)
            if subdivide and any(first["time"] < t < last["time"] for t in (start, end)):
                segment = [dict(first, bezier_free=True), last]
                for t in [first["time"], *curves.sample_times(first, last, fields)]:
                    values = {c: curves.value_at(segment, c, t) for c in fields}
                    flags = {k: first[k] for k in FLAGS if k in first}
                    expanded.append({"time": t, "interpolation": curves.LINEAR, **values, **flags})
            else:
                expanded.append(first)
        frames = [*expanded, frames[-1]]
    for t in (start, end):
        if frames[0]["time"] < t < frames[-1]["time"] and all(f["time"] != t for f in frames):
            values = {c: curves.value_at(frames, c, t) for c in fields}
            frames, i = curves.put(frames, t, values, exact=True)
            # IK flags step independently of the continuous IK mix and softness.
            before = frames[i - 1]
            frames[i].update({k: before[k] for k in FLAGS if k in before})
    return [dict(f, time=f["time"] - start) for f in frames if start <= f["time"] <= end]


def _discrete(keys, start, end, *, field="time", carry=False):
    result = []
    for row in keys:
        time = row.get(field, 0.)
        if start <= time <= end:
            result.append({**copy.deepcopy(row), field: time - start})
        elif carry and time < start:
            result = [{**copy.deepcopy(row), field: 0.}]
        if carry and time == start and len(result) > 1:
            result = result[-1:]
    return result


def _live(source, start, end, duration):
    data = copy.deepcopy(source)
    meta = data["Meta"]
    meta["Duration"] = end - start
    for curve in data["Curves"]:
        frames = decode_curve(curve["Segments"], restricted=meta.get("AreBeziersRestricted", False))
        keys = _slice(frames, ("value",), start, end, cubism=True)
        curve["Segments"] = encode_curve(keys, end - start, {"min": -math.inf, "max": math.inf})
    # A cut in the middle of a take must not restart a per-curve fade.
    for row in [meta, *data["Curves"]]:
        if start and "FadeInTime" in row:
            row["FadeInTime"] = 0.
        if end < duration and "FadeOutTime" in row:
            row["FadeOutTime"] = 0.
    if "UserData" in data:
        data["UserData"] = _discrete(data["UserData"], start, end, field="Time")
    _motion_meta(data)
    return data


def _store(target, keys, *path):
    if keys:
        for item in path[:-1]:
            target = target.setdefault(item, {})
        target[path[-1]] = keys


def _constraint_tracks(result, field, entries, start, end, version, sample):
    kind = "path" if field == "paths" else field
    for name, timelines in entries.items():
        for prop, raw in ({"": timelines} if isinstance(timelines, list) else timelines).items():
            if kind == "physics" and prop == "reset":
                keys = _discrete(raw, start, end)
            else:
                ref = Binding(kind, name, prop)
                frames = ref.decode(raw, version)
                selected = _slice(frames, ref.fields(version), start, end, sample=sample)
                keys = ref.encode(selected, version, end - start)
            _store(result, keys, field, name, *((prop,) if prop else ()))


def _attachments(result, field, entries, start, end, version, sample):
    for skin, slots in entries.items():
        for slot, names in slots.items():
            for name, actions in names.items():
                tracks = {"deform": actions} if field == "deform" else actions
                for prop, raw in tracks.items():
                    if prop == "deform":
                        keys = spine_attachments.trim_deform(raw, start, end, version, sample=sample)
                    elif prop == "sequence":
                        keys = spine_attachments.trim_sequence(raw, start, end, version)
                    else:
                        raise AnimationEditingError(f"Unknown attachment timeline: {prop}")
                    _store(result, keys, field, skin, slot, name, *((prop,) if field == "attachments" else ()))


def _spine(source, start, end, version, sample):
    result = {}
    for field, entries in source.items():
        if field in ("drawOrder", "draworder", "events"):
            _store(result, _discrete(entries, start, end, carry=field != "events"), field)
        elif field == "drawOrderFolder":
            def cut(row):
                keys = _discrete(row["keys"], start, end, carry=True)
                # Before the first key a folder still enforces its local setup order.
                return {**copy.deepcopy(row), "keys": keys or [{"time": 0.}]}
            result[field] = ({k: cut(row) for k, row in entries.items()} if isinstance(entries, dict)
                             else [cut(row) for row in entries])
        elif field in ("bones", "slots"):
            for name, timeline in entries.items():
                for prop, raw in timeline.items():
                    if prop in ("attachment", "inherit"):
                        keys = _discrete(raw, start, end, carry=True)
                    elif field == "slots" and prop in slot_colors.FIELDS:
                        frames = slot_colors.decode(prop, raw, version)
                        selected = _slice(frames, slot_colors.FIELDS[prop], start, end, sample=sample)
                        keys = slot_colors.encode(prop, selected, version, end - start)
                    elif field == "bones" and prop in BONE_FIELDS:
                        frames = decode_bone_track(raw, prop, version)
                        if prop == "rotate" and version.startswith("3."):
                            # Legacy RotateTimeline interpolates along the shortest arc.
                            for prev, row in zip(frames, frames[1:], strict=False):
                                row["angle"] = prev["angle"] + (row["angle"] - prev["angle"] + 180) % 360 - 180
                        selected = _slice(frames, BONE_FIELDS[prop], start, end, sample=sample)
                        keys = encode_bone_track(selected, prop, version, end - start)
                    else:
                        raise AnimationEditingError(f"Unknown Spine timeline: {field}/{prop}")
                    _store(result, keys, field, name, prop)
        elif field in (*KINDS, "paths"):
            _constraint_tracks(result, field, entries, start, end, version, sample)
        elif field in ("attachments", "deform"):
            _attachments(result, field, entries, start, end, version, sample)
        else:
            raise AnimationEditingError(f"Unknown Spine timeline: {field}")
    return result


def extract(session, name: str, destination: str, start: float, end: float, *,
            sound: bytes | None = None, match_runtime=False):
    """Commit curves, event offsets, settings and optional pre-cut PCM data in one undo record."""
    project = session.project
    original = project._animation(name)
    settings = timing(session, name)
    _name(destination)
    if not 0 <= _number(start, "start") < _number(end, "end") <= settings.duration:
        raise AnimationEditingError("Select an interval within this motion.")
    live = project.kind == "live2d"
    if live and destination in session.original_document["FileReferences"].get("Motions", {}):
        raise AnimationEditingError(f"Motion group already exists: {destination}")
    if start == 0 and end == settings.duration:
        motion = copy.deepcopy(original)
    elif live:
        motion = _live(original, start, end, settings.duration)
    else:
        motion = _spine(original, start, end, project.version, match_runtime)

    def apply():
        project.create_animation(destination, duration=end - start, loop=settings.loop, fps=settings.fps)
        shot = camera.track(project, name)
        camera.store(project, destination, shot if start == 0 and end == settings.duration else shot.cut(start, end))
        if live:
            colors = live2d_colors.tracks(project, name)
            live2d_colors.store(project, destination, colors if start == 0 and end == settings.duration else
                                tuple(row.cut(start, end) for row in colors))
            project.motions[destination] = motion
            entry = session._motion_entry(name)
            target = session._motion_entry(destination, create=True)
            if start == 0 and "FadeInTime" in entry:
                target["FadeInTime"] = entry["FadeInTime"]
            if end == settings.duration and "FadeOutTime" in entry:
                target["FadeOutTime"] = entry["FadeOutTime"]
            if sound is not None:
                session._attach_voice(destination, sound)
        else:
            project.document["animations"][destination] = motion
    _commit(session, apply)
