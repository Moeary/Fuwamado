"""Spine slot light colors and opacity. Keep two-color dark keys and existing channel layouts."""
from __future__ import annotations

from dataclasses import dataclass

from ..studio.animation_editing import AnimationEditingError, _number
from ..studio.editor_session import clone_json, decode_bone_track, encode_bone_track
from . import curves

RGB = ("r", "g", "b")
ALPHA = ("a",)
RGBA = (*RGB, *ALPHA)
DARK = ("r2", "g2", "b2")
FIELDS = {"color": RGBA, "rgba": RGBA, "twoColor": (*RGBA, *DARK), "rgba2": (*RGBA, *DARK),
          "rgb2": (*RGB, *DARK), "rgb": RGB, "alpha": ALPHA}


def parts(text: str, fields=RGBA) -> dict:
    raw = text.strip().removeprefix("#") if isinstance(text, str) else ""
    if len(raw) != 2 * len(fields) or any(c not in "0123456789abcdefABCDEF" for c in raw):
        raise AnimationEditingError("Invalid Spine color. Use RRGGBBAA.")
    return {key: value / 255 for key, value in zip(fields, bytes.fromhex(raw), strict=True)}


def color(values: dict, fields=RGBA) -> str:
    return bytes(max(0, min(255, round(_number(values[k], k) * 255))) for k in fields).hex()


def decode(channel: str, raw: list, version: str) -> list:
    fields = FIELDS[channel]
    keys = []
    for row in raw:
        key = dict(row)
        if channel == "alpha":
            key["a"] = key.pop("value", 0)
        else:
            dual = "r2" in fields
            key.update(parts(key.pop("light" if dual else "color", ""), RGBA if "a" in fields else RGB))
            if dual:
                key.update(parts(key.pop("dark", ""), DARK))
        keys.append(key)
    return decode_bone_track(keys, channel, version, fields=fields)


def encode(channel, frames, version, duration):
    fields = FIELDS[channel]
    keys = encode_bone_track(frames, channel, version, duration, fields=fields)
    for row in keys:
        if channel == "alpha":
            row["value"] = row["a"]
        else:
            dual = "r2" in fields
            row["light" if dual else "color"] = color(row, RGBA if "a" in fields else RGB)
            if dual:
                row["dark"] = color(row, DARK)
        for field in fields:
            del row[field]
    return keys


def tracks(session, slot, animation):
    if not animation:
        return {}
    source = session.project._animation(animation).get("slots", {}).get(slot, {})
    return {k: v for k, v in source.items() if k in FIELDS and v}


def values_at(session, slot: str, animation: str, seconds: float) -> dict:
    setup = session.slot(slot)
    result = {**parts(setup.get("color", "ffffffff")), **parts(setup.get("dark", "000000"), DARK)}
    for channel, raw in tracks(session, slot, animation).items():
        keys = decode(channel, raw, session.project.version)
        if seconds >= keys[0]["time"]:
            result.update({f: curves.value_at(keys, f, seconds) for f in FIELDS[channel]})
    return result


@dataclass(frozen=True)
class Edit:
    slot: str
    animation: str
    updates: dict

    def apply(self, document):
        if not self.animation:
            next(row for row in document["slots"] if row["name"] == self.slot).update(self.updates)
            return
        data = document["animations"][self.animation]
        target = data.setdefault("slots", {}).setdefault(self.slot, {})
        for channel, keys in self.updates.items():
            if keys:
                target[channel] = keys
            else:
                target.pop(channel, None)
        if not target:
            data["slots"].pop(self.slot)
        if not data["slots"]:
            data.pop("slots", None)

    def preview(self, session):
        detached = clone_json(session.document)
        self.apply(detached)
        return detached

    def commit(self, session):
        def change():
            self.apply(session.document)
            if self.animation:
                session.project.modified.add(self.animation)
        session._change(change)


def key(session, slot: str, animation: str, seconds: float, text: str, *, mode="rgba", interpolation="", dark=None) -> Edit:
    """Insert or change the selected components. Never overlay a conflicting second RGBA track."""
    fields = {"rgba": RGBA, "rgb": RGB, "alpha": ALPHA}[mode]
    values = values_at(session, slot, animation, seconds)
    parsed = parts(text)
    values.update({f: parsed[f] for f in fields})
    if dark is not None:
        values.update(parts(dark, DARK))
    if not animation:
        setup = {"color": color(values)}
        if dark is not None:
            setup["dark"] = color(values, DARK)
        return Edit(slot, "", setup)
    if not 0 <= _number(seconds, "time") <= session.duration(animation):
        raise AnimationEditingError("The slot key falls outside the animation.")
    version = session.project.version
    known = tracks(session, slot, animation)
    full = [c for c in known if set(RGBA) <= set(FIELDS[c])]
    channels = []
    if full:
        if len(known) != 1:
            raise AnimationEditingError("Overlapping RGBA and color channels require separate edits.")
        channels = full
    elif version.startswith("3.8."):
        channels = ["twoColor" if dark is not None else "color"]
    elif not known and mode == "rgba":
        channels = ["rgba2" if dark is not None else "rgba"]
    else:
        if "r" in fields:
            channels.append(next((k for k in known if k in ("rgb", "rgb2")), "rgb2" if dark is not None else "rgb"))
        if "a" in fields:
            channels.append("alpha")
    updates = {}
    for channel in channels:
        frames = decode(channel, known.get(channel, []), version)
        frame_values = {k: values[k] for k in FIELDS[channel]}
        frames, i = curves.put(frames, seconds, frame_values)
        if interpolation:
            frames = curves.interpolate(frames, i, interpolation)
            if interpolation == curves.BEZIER:
                frames[i]["bezier"] = {k: [.33, 0, .67, 1] for k in frame_values}
                frames[i].pop("bezier_value_scale", None)
        updates[channel] = encode(channel, frames, version, session.duration(animation))
    return Edit(slot, animation, updates)


def remove(session, slot: str, animation: str, channel: str, seconds: float) -> Edit:
    source = tracks(session, slot, animation)
    if channel not in source:
        raise AnimationEditingError("This slot has no matching color track.")
    keys = source[channel]
    kept = [frame for frame in keys if abs(frame.get("time", 0) - seconds) > curves.SAME_TIME]
    if len(kept) == len(keys):
        raise AnimationEditingError("No slot color key at this time.")
    return Edit(slot, animation, {channel: kept})
