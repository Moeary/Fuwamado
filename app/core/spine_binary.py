"""Read Spine 4.3 binary exports into the editor's same-version JSON document.

The native converter in the application ends at 4.2. This reader never downlevels
the rig, opens textures or follows paths from the binary. Bad indices, truncated
tracks and unknown data stop the import before a preview is loaded.
"""
from __future__ import annotations

import base64
import math
import re
import struct
from pathlib import Path

from ..studio.animation_editing import INHERIT_MODES, AnimationEditingError

CONSTRAINTS = ("ik", "path", "transform", "physics", "slider")
PROPS = ("rotate", "x", "y", "scaleX", "scaleY", "shearY")
MIX = ("mixRotate", "mixX", "mixY", "mixScaleX", "mixScaleY", "mixShearY")
DYNAMICS = ("inertia", "strength", "damping", "mass", "wind", "gravity", "mix")
SCALE_Y = ("none", "uniform", "volume")
ATTACHMENTS = ("region", "boundingbox", "mesh", "linkedmesh", "path", "point", "clipping")
SLOTS = ("attachment", "rgba", "rgb", "rgba2", "rgb2", "alpha")
BONES = ("rotate", "translate", "translatex", "translatey", "scale", "scalex", "scaley",
         "shear", "shearx", "sheary", "inherit")
FLOAT = struct.Struct(">f")
MAX_BYTES = 64 * 1024 * 1024


def _check(ok, text):
    if not ok:
        raise ValueError(text)


def _put(table, name, value):
    _check(name not in table, f"duplicate entry {name!r}")
    table[name] = value


def _ref(table, index):
    if not 0 <= index < len(table):
        raise ValueError(f"index {index} is outside a table of {len(table)} entries")
    return table[index]


class _Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.budget = 8_000_000
        self.bones = []
        self.slots = []
        self.skins = []
        self.constraints = []
        self.links = []
        self.events = {}
        self.event_names = []

    def raw(self, n):
        start = self.pos
        if n < 0 or start + n > len(self.data):
            raise ValueError("truncated field")
        self.pos += n
        return self.data[start:self.pos]

    def byte(self):
        v = self.data[self.pos]
        self.pos += 1
        return v

    def uint(self):
        """Unsigned LEB128, at most 32 bits."""
        first = self.byte()
        if first < 128:
            return first
        value = first & 127
        for shift in (7, 14, 21, 28):
            n = self.byte()
            value |= (n & 127) << shift
            if n < 128 and value <= 0xffffffff:
                return value
        raise ValueError("invalid variable-length integer")

    def signed(self):
        n = self.uint()
        return (n >> 1) ^ -(n & 1)

    def items(self, n=None, *, limit=1_000_000):
        count = self.uint() if n is None else n
        _check(0 <= count <= min(limit, self.budget, len(self.data) - self.pos), "invalid collection length")
        self.budget -= count
        return range(count)

    def boolean(self):
        return _ref((False, True), self.byte())

    def scalar(self):
        v = FLOAT.unpack_from(self.data, self.pos)[0]
        self.pos += 4
        _check(math.isfinite(v), "non-finite float")
        return v

    def numbers(self, fields):
        return {key: self.scalar() for key in fields}

    def text(self, *, required=False):
        size = self.uint()
        _check(size <= 1_048_577, "string too long")
        result = self.raw(size - 1).decode("utf-8") if size else None
        _check((result or not required) and (not result or "\0" not in result), "missing or invalid name")
        return result

    def string(self, *, required=True):
        result = _ref(self.strings, self.uint())
        _check(result or not required, "missing string reference")
        return result

    def bone(self):
        return _ref(self.bones, self.uint())["name"]

    def slot(self):
        return _ref(self.slots, self.uint())["name"]

    def read(self):
        fingerprint = base64.b64encode(self.raw(8)).decode("ascii").rstrip("=")
        version = self.text(required=True)
        _check(re.fullmatch(r"4\.3\.\d+(?:-beta)?", version), "unsupported skeleton revision")
        meta = {"hash": fingerprint, "spine": version,
                **self.numbers(("x", "y", "width", "height", "referenceScale"))}
        self.extra = self.boolean()
        if self.extra:
            meta["fps"] = self.scalar()
            for field in ("images", "audio"):
                if value := self.text():
                    meta[field] = value
        self.strings = [None] + [self.text() for _ in self.items()]
        for i in self.items(limit=65_536):
            row = {"name": self.text(required=True)}
            if i:
                row["parent"] = self.bone()
            row.update(self.numbers(("rotation", "x", "y", "scaleX", "scaleY", "shearX", "shearY")))
            row.update(inherit=_ref(INHERIT_MODES, self.byte()), length=self.scalar(), skin=self.boolean())
            if self.extra:
                row.update(color=self.raw(4).hex(), icon=self.text() or "", iconSize=self.scalar(),
                           iconRotation=self.scalar(), visible=self.boolean())
            self.bones.append(row)
        for _ in self.items(limit=65_536):
            row = {"name": self.text(required=True), "bone": self.bone(), "color": self.raw(4).hex()}
            dark = self.raw(4)
            if dark != b"\xff" * 4:
                row["dark"] = dark[1:].hex()
            if attachment := self.string(required=False):
                row["attachment"] = attachment
            row["blend"] = _ref(("normal", "additive", "multiply", "screen"), self.uint())
            if self.extra:
                row["visible"] = self.boolean()
            self.slots.append(row)
        for table in self.bones, self.slots:
            _check(len({item["name"] for item in table}) == len(table), "duplicate bone or slot")
        self.constraints = [self.constraint() for _ in self.items(limit=65_536)]
        if size := self.uint():
            self.skins.append({"name": "default", "attachments": self.attachments(size)})
        for _ in self.items(limit=65_536):
            skin = {"name": self.text(required=True)}
            if self.extra:
                skin["color"] = self.raw(4).hex()
            if bones := [self.bone() for _ in self.items()]:
                skin["bones"] = bones
            for _ in self.items():
                constraint = _ref(self.constraints, self.uint())
                skin.setdefault(constraint["type"], []).append(constraint["name"])
            skin["attachments"] = self.attachments(self.uint())
            self.skins.append(skin)
        _check(len({item["name"] for item in self.skins}) == len(self.skins), "duplicate skin")
        for mesh, index in self.links:
            source = _ref(self.skins, index)
            mesh["skin"] = source["name"]
            parent = source["attachments"][mesh["slot"]][mesh["source"]]
            _check(parent["type"] == "mesh", "invalid linked mesh source")
        for _ in self.items():
            name = self.text(required=True)
            event = {"int": self.signed(), "float": self.scalar(), "string": self.text() or ""}
            if sound := self.text():
                event.update(audio=sound, volume=self.scalar(), balance=self.scalar())
            _put(self.events, name, event)
        self.event_names = list(self.events)
        animations = {}
        for _ in self.items(limit=65_536):
            name = self.text(required=True)
            _put(animations, name, self.animation())
        names = tuple(animations)
        for row in self.constraints:
            if row["type"] == "slider":
                row["animation"] = _ref(names, self.uint())
        _check(self.pos == len(self.data), "unexpected trailing data")
        return {"skeleton": meta, "bones": self.bones, "slots": self.slots, "constraints": self.constraints,
                "skins": self.skins, "events": self.events, "animations": animations}

    def constraint(self):
        name = self.text(required=True)
        kind = _ref(CONSTRAINTS, self.byte())
        row = {"type": kind, "name": name}
        if kind in ("ik", "transform", "path"):
            row["bones"] = [self.bone() for _ in self.items()]
            row[{"ik": "target", "transform": "source", "path": "slot"}[kind]] = self.slot() if kind == "path" else self.bone()
        elif kind == "physics":
            row["bone"] = self.bone()
        flags = self.byte()
        row["skin"] = bool(flags & 1)
        if kind == "ik":
            if flags & 2:
                row["scaleY"] = _ref(SCALE_Y, self.byte())
            row.update(bendPositive=not flags & 4, compress=bool(flags & 8), stretch=bool(flags & 16),
                       mix=self.amount(flags >> 5), softness=self.scalar() if flags & 128 else 0.)
        elif kind == "transform":
            row.update(localSource=bool(flags & 2), localTarget=bool(flags & 4), additive=bool(flags & 8),
                       clamp=bool(flags & 16))
            props = row["properties"] = {}
            for _ in range(flags >> 5):
                prop = _ref(PROPS, self.byte())
                goal = {}
                _put(props, prop, {"offset": self.scalar(), "to": goal})
                for _ in self.items(self.byte(), limit=6):
                    dest = _ref(PROPS, self.byte())
                    _put(goal, dest, self.numbers(("offset", "max", "scale")))
            for fields in (("rotation", *PROPS[1:]), MIX):
                bits = self.byte()
                for i, key in enumerate(fields):
                    row[key] = self.scalar() if bits & (1 << i) else 0.
        elif kind == "path":
            row["positionMode"] = ("fixed", "percent")[(flags >> 1) & 1]
            row["spacingMode"] = ("length", "fixed", "percent", "proportional")[(flags >> 2) & 3]
            row["rotateMode"] = _ref(("tangent", "chain", "chainScale"), (flags >> 4) & 3)
            if flags & 128:
                row["rotation"] = self.scalar()
            row.update(self.numbers(("position", "spacing", *MIX[:3])))
        elif kind == "physics":
            for i, field in enumerate(("x", "y", "rotate", "scaleX", "shearX", "limit"), 1):
                if flags & (1 << i):
                    row[field] = self.scalar()
            if (scale := row.get("scaleX", 0)) < 0:
                mode = 2 if scale < -2 else 1
                row.update(scaleY=SCALE_Y[mode], scaleX=-mode - scale)
            row["fps"] = self.byte()
            _check(row["fps"], "invalid physics rate")
            row.update(self.numbers(DYNAMICS[:3]))
            if flags & 128:
                inverse = self.scalar()
                _check(inverse > 0, "invalid physics mass")
                row["mass"] = 1 / inverse
            row.update(self.numbers(("wind", "gravity")))
            bits = self.byte()
            for i, field in enumerate(DYNAMICS):
                if bits & (1 << i):
                    row[field + "Global"] = True
            if bits & 128:
                row["mix"] = self.scalar()
        else:
            row.update(loop=bool(flags & 2), additive=bool(flags & 4))
            if flags & 8:
                row["max" if self.extra and flags & 64 else "time"] = self.scalar()
            row["mix"] = self.amount(flags >> 4)
            if flags & 64:
                row["local"] = bool(flags & 128)
                row["bone"] = self.bone()
                row["from"] = self.scalar()
                row["property"] = _ref(PROPS, self.byte())
                row.update(self.numbers(("to", "scale")))
        return row

    def amount(self, bits):
        return (self.scalar() if bits & 2 else 1.) if bits & 1 else 0.

    def attachments(self, count):
        slots = {}
        for _ in self.items(count, limit=len(self.slots)):
            slot = self.slot()
            cells = {}
            for _ in self.items():
                key = self.string()
                _put(cells, key, self.attachment())
            _put(slots, slot, cells)
        return slots

    def vertices(self, row, weighted):
        count = self.uint()
        _check(0 < count <= 65_535, "invalid vertex count")
        if not weighted:
            row["vertices"] = self.array(count * 2)
        else:
            size = self.uint()
            vertices = []
            used = 0
            for _ in self.items(count):
                n = self.uint()
                _check(0 < n <= len(self.bones), "invalid weight count")
                vertices.append(n)
                used += 1 + n
                for _ in self.items(n):
                    index = self.uint()
                    _ref(self.bones, index)
                    vertices.extend((index, self.scalar(), self.scalar(), self.scalar()))
            _check(size == used, "incorrect weight table size")
            row["vertices"] = vertices
        return count

    def array(self, count):
        return [self.scalar() for _ in self.items(count)]

    def attachment(self):
        flags = self.byte()
        kind = _ref(ATTACHMENTS, flags & 7)
        row = {"type": kind}
        if flags & 8:
            row["name"] = self.string()
        if kind in ("region", "mesh", "linkedmesh"):
            if flags & 16:
                row["path"] = self.string()
            if flags & 32:
                row["color"] = self.raw(4).hex()
            if flags & 64:
                seq = row["sequence"] = {k: self.uint() for k in ("count", "start", "digits", "setup")}
                _check(0 <= seq["setup"] < seq["count"] <= 65_535 and seq["digits"] <= 64, "invalid sequence")
            if kind == "region":
                if flags & 128:
                    row["rotation"] = self.scalar()
                row.update(self.numbers(("x", "y", "scaleX", "scaleY", "width", "height")))
                return row
            if kind == "mesh":
                hull = row["hull"] = self.uint()
                count = self.vertices(row, flags & 128)
                _check(3 <= hull <= count, "invalid mesh hull")
                row["uvs"] = self.array(count * 2)
                triangles = row["triangles"] = [self.uint() for _ in self.items((2 * count - hull - 2) * 3)]
                _check(all(i < count for i in triangles), "mesh index outside the vertex list")
                # JSON derives timeline slots from each inheriting linked mesh.
                for _ in self.items():
                    self.slot()
                if self.extra:
                    row["edges"] = [self.uint() for _ in self.items()]
            else:
                row["timelines"] = bool(flags & 128)
                row["slot"] = self.slot()
                self.links.append((row, self.uint()))
                row["source"] = self.string()
            if self.extra:
                row.update(self.numbers(("width", "height")))
            return row
        if kind == "point":
            row.update(self.numbers(("rotation", "x", "y")))
        elif kind == "path":
            row.update(closed=bool(flags & 16), constantSpeed=bool(flags & 32))
            count = row["vertexCount"] = self.vertices(row, flags & 64)
            _check(count % 3 == 0, "invalid path lengths")
            row["lengths"] = self.array(count // 3)
        else:
            if kind == "clipping":
                row.update(end=self.slot(), convex=bool(flags & 32), inverse=bool(flags & 64))
            row["vertexCount"] = self.vertices(row, flags & 16)
        if self.extra:
            row["color"] = self.raw(4).hex()
        return row

    def animation(self):
        self.uint()  # number of allocated timelines, independent of the number of groups
        data = {}
        for section, names in (("slots", SLOTS), ("bones", BONES)):
            for _ in self.items():
                name = self.slot() if section == "slots" else self.bone()
                properties = {}
                for _ in self.items():
                    prop = _ref(names, self.byte())
                    _put(properties, prop, self.track(prop))
                _put(data.setdefault(section, {}), name, properties)
        for section in ("ik", "transform", "path", "physics", "slider"):
            for _ in self.items():
                index = self.uint() - int(section == "physics")
                if index == -1:
                    name = ""  # global physics
                else:
                    constraint = _ref(self.constraints, index)
                    _check(constraint["type"] == section, "constraint timeline type mismatch")
                    name = constraint["name"]
                if section in ("ik", "transform"):
                    keys = self.track(section)
                else:
                    fields = {"path": ("position", "spacing", "mix"), "slider": ("time", "mix"),
                              "physics": (*DYNAMICS[:3], None, *DYNAMICS[3:], "reset")}[section]
                    keys = {}
                    for _ in self.items():
                        prop = _ref(fields, self.byte())
                        _check(prop, "unknown physics timeline")
                        _put(keys, prop, self.track("pathMix" if section == "path" and prop == "mix" else prop))
                _put(data.setdefault(section, {}), name, keys)
        for _ in self.items():
            skin = _ref(self.skins, self.uint())
            dest = data.setdefault("attachments", {}).setdefault(skin["name"], {})
            for _ in self.items():
                slot = self.slot()
                for _ in self.items():
                    key = self.string()
                    target = skin["attachments"][slot][key]
                    prop = _ref(("deform", "sequence"), self.byte())
                    tracks = dest.setdefault(slot, {}).setdefault(key, {})
                    frames = self.track(prop)
                    if prop == "deform":
                        if target["type"] == "linkedmesh":
                            parent = next(s for s in self.skins if s["name"] == target["skin"])
                            target = parent["attachments"][target["slot"]][target["source"]]
                        vertices = target["vertices"]
                        count = target["vertexCount"] if "vertexCount" in target else len(target["uvs"]) // 2
                        length = count * 2 if len(vertices) == count * 2 else (len(vertices) - count) // 2
                        _check(all(r.get("offset", 0) + len(r.get("vertices", ())) <= length for r in frames),
                               "deform outside the vertex list")
                    _put(tracks, prop, frames)
        if count := self.uint():
            data["drawOrder"] = self.order([s["name"] for s in self.slots], count)
        for _ in self.items():
            members = [self.slot() for _ in self.items(limit=len(self.slots))]
            data.setdefault("drawOrderFolder", []).append({"slots": members, "keys": self.order(members, self.uint())})
        for _ in self.items():
            t = self.scalar()
            name = _ref(self.event_names, self.uint())
            event = {"time": t, "name": name, "int": self.signed(), "float": self.scalar()}
            if (text := self.text()) is not None:
                event["string"] = text
            if self.events[name].get("audio"):
                event.update(volume=self.scalar(), balance=self.scalar())
            data.setdefault("events", []).append(event)
        if self.extra:
            data["color"] = self.raw(4).hex()
        return data

    def order(self, members, count):
        keys = []
        for _ in self.items(count):
            row = {"time": self.scalar()}
            for _ in self.items(limit=len(members)):
                slot = _ref(members, self.uint())
                offset = self.uint()
                if offset > 0x7fffffff:
                    offset -= 0x100000000
                row.setdefault("offsets", []).append({"slot": slot, "offset": offset})
            keys.append(row)
        return keys

    def track(self, prop):
        count = self.uint()
        _check(count > 0, "empty timeline")
        if prop in ("attachment", "inherit", "reset", "sequence"):
            return [self.discrete(prop) for _ in self.items(count)]
        fields = {"translate": ("x", "y"), "scale": ("x", "y"), "shear": ("x", "y"),
                  "transform": MIX, "pathMix": MIX[:3]}.get(prop, ("value",))
        width = {"rgba": 4, "rgb": 3, "rgba2": 7, "rgb2": 6, "ik": 2}.get(prop, len(fields))
        self.uint()  # Bezier storage hint
        frames = []
        for i in self.items(count):
            if prop == "ik":
                flags = self.byte()
                frame = {"time": self.scalar(), "mix": self.amount(flags), "softness": self.scalar() if flags & 4 else 0.,
                         "bendPositive": bool(flags & 8), "compress": bool(flags & 16), "stretch": bool(flags & 32)}
            else:
                frame = {"time": self.scalar()}
                if prop == "alpha":
                    frame["value"] = self.byte() / 255
                elif prop in ("rgb", "rgba"):
                    frame["color"] = self.raw(width).hex()
                elif prop in ("rgb2", "rgba2"):
                    frame.update(light=self.raw(width - 3).hex(), dark=self.raw(3).hex())
                elif prop != "deform":
                    frame.update(self.numbers(fields))
            if i:
                # The arriving key carries the shape of the preceding segment.
                shape = (flags >> 6) if prop == "ik" else self.byte()
                if shape == 1:
                    frames[-1]["curve"] = "stepped"
                elif shape == 2:
                    frames[-1]["curve"] = self.array(width * 4)
                else:
                    _check(shape == 0, "unknown curve type")
            # Only deformation stores the payload after the incoming curve.
            if prop == "deform" and (size := self.uint()):
                frame.update(offset=self.uint(), vertices=self.array(size))
            frames.append(frame)
        return frames

    def discrete(self, prop):
        row = {"time": self.scalar()}
        if prop == "attachment":
            row["name"] = self.string(required=False)
        elif prop == "inherit":
            row["inherit"] = _ref(INHERIT_MODES, self.byte())
        elif prop == "sequence":
            from ..studio.spine_sequence import MODES

            packed = int.from_bytes(self.raw(4), "big")
            row.update(mode=_ref(MODES, packed & 15), index=packed >> 4, delay=self.scalar())
        return row

def decode(data: bytes) -> dict:
    if len(data) > MAX_BYTES:
        raise AnimationEditingError("Spine 4.3 skeleton exceeds 64 MiB.")
    reader = _Reader(data)
    try:
        return reader.read()
    except (ValueError, IndexError, KeyError, struct.error) as exc:
        raise AnimationEditingError(f"Invalid Spine 4.3 skeleton at byte {reader.pos}: {exc}") from exc


def read(path: Path) -> dict:
    with path.open("rb") as file:
        return decode(file.read(MAX_BYTES + 1))
