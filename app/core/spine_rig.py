"""Transactional Spine rig edits. Only named references and explicit bone indices are rewritten."""
from __future__ import annotations

from functools import wraps

from ..studio import spine_order
from ..studio.animation_editing import AnimationEditingError as Error
from ..studio.animation_editing import _number
from ..studio.editor_session import clone_json
from .spine_geometry import integer, setup_world, skins

KINDS = ("ik", "transform", "path", "physics", "slider")


def constraints(data):
    for kind in KINDS:
        for c in data.get(kind, ()):
            yield kind, c
    for c in data.get("constraints", ()):
        yield c["type"], c


def _fresh(name, table):
    if not isinstance(name, str) or not name.strip() or any(ord(c) < 32 for c in name) or len(name) > 512:
        raise Error("Enter a name of 1 to 512 printable characters.")
    name = name.strip()
    if name in table:
        raise Error(f"Name already in use: {name}")
    return name


def _replace(row, field, old, new):
    if row.get(field) == old:
        row[field] = new


def _listed(row, field, old, new):
    if old in row.get(field, ()):
        row[field] = [new if v == old else v for v in row[field]]


def _key(table, old, new):
    if old in table:
        if new in table:
            raise Error(f"Reference already exists: {new}")
        table[new] = table.pop(old)


def _attachments(data):
    for table in skins(data).values():
        for slot, rows in table.items():
            for row in rows.values():
                yield slot, row


def _bone_refs(data):
    """Only bone references. Attachment, slot and constraint names may all be identical."""
    for bone in data["bones"]:
        yield False, bone, "parent"
    for slot in data.get("slots", ()):
        yield False, slot, "bone"
    for kind, row in constraints(data):
        yield True, row, "bones"
        yield False, row, "bone"
        if kind != "path":
            yield False, row, "target"
            yield False, row, "source"
    if isinstance(data.get("skins"), list):
        for skin in data["skins"]:
            yield True, skin, "bones"


def _slot_refs(data):
    for kind, row in constraints(data):
        if kind == "path":
            yield row, "slot"
            yield row, "target"
    for _, row in _attachments(data):
        if row.get("type") == "clipping":
            yield row, "end"
        if row.get("source"):
            yield row, "slot"


def _slot_tracks(motion):
    yield motion.get("slots", {})
    for field in ("attachments", "deform", "ffd"):
        yield from motion.get(field, {}).values()


def _remap_weights(data, before, after):
    """Spine stores weighted points as count, then (bone index, x, y, weight) tuples.

    Neither a vertex nor its influences change order. Every deform key thus keeps
    its original offsets, including sparse keys and linked meshes in other skins.
    """
    positions = {name: n for n, name in enumerate(after)}
    mapping = [positions.get(name) for name in before]
    for _, row in _attachments(data):
        points = row.get("vertices")
        if not points:
            continue
        count = integer(row.get("vertexCount", len(row.get("uvs", ())) // 2), "vertex count")
        if not isinstance(points, list) or not 0 < count <= 65536:
            raise Error("Cannot safely remap these attachment vertices.")
        if len(points) == 2 * count:
            continue
        p = 0
        for _ in range(count):
            n = integer(points[p], "influence count") if p < len(points) else 0
            p += 1
            if n < 1 or p + 4 * n > len(points):
                raise Error("Incomplete weighted vertex.")
            for index in range(p, p + 4 * n, 4):
                old = integer(points[index], "bone index")
                if not 0 <= old < len(mapping):
                    raise Error("Unexpected weighted bone index.")
                if mapping[old] is None:
                    raise Error(f"Still used by weighted vertices: {before[old]}")
                points[index] = mapping[old]
            p += 4 * n
        if p != len(points):
            raise Error("Unexpected trailing vertex data.")


def _descendants(bones, name):
    names = {name}
    for bone in bones.values():
        if bone.get("parent") in names:
            names.add(bone["name"])
    return names


def _check_ik(bones, chain, target):
    if (not 1 <= len(chain) <= 2 or target not in bones or any(n not in bones for n in chain)
            or not bones[chain[0]].get("parent") or target in _descendants(bones, chain[0])
            or len(chain) == 2 and bones[chain[1]].get("parent") != chain[0]):
        raise Error("IK requires one or two consecutive non-root bones and a target outside their branch.")


def _building(operation):
    @wraps(operation)
    def apply(self, *args, **kwargs):
        try:
            return operation(self, *args, **kwargs)
        except Exception:
            # A failed operation may already have rewritten part of a detached
            # graph. Discard the proposal instead of accepting a partial edit.
            self.failed = True
            raise
    return apply


class Rig:
    """A detached proposal. The caller can try it on a renderer before committing it once."""

    def __init__(self, session):
        self.failed = False
        self.revision = session._revision
        self.version = session.project.version
        self.document = clone_json(session.document)
        self.bones = {b["name"]: b for b in self.document["bones"]}
        self.slots = {s["name"]: s for s in self.document.get("slots", ())}
        self.regions = {r["name"]: r["size"] for r in session.atlas_regions()}
        self.slot_names = {s: s for s in self.slots}
        self.bone_names = {b: b for b in self.bones}
        self.focus = "bone", next(iter(self.bones))
        self.animations = self.document.get("animations", {})

    @_building
    def rename(self, kind, old, name):
        if kind not in ("bone", "slot", "ik"):
            raise Error("Choose a bone, slot or IK constraint.")
        if kind == "ik":
            table = {c["name"]: c for t, c in constraints(self.document) if t == kind}
        else:
            table = self.bones if kind == "bone" else self.slots
        if old not in table:
            raise Error(f"Missing {kind}: {old}")
        name = _fresh(name, table)
        if kind == "bone":
            for many, row, field in _bone_refs(self.document):
                (_listed if many else _replace)(row, field, old, name)
            for motion in self.animations.values():
                _key(motion.get("bones", {}), old, name)
            self.bone_names = {b: name if v == old else v for b, v in self.bone_names.items()}
        elif kind == "slot":
            for row, field in _slot_refs(self.document):
                _replace(row, field, old, name)
            for attachments in skins(self.document).values():
                _key(attachments, old, name)
            for motion in self.animations.values():
                for tracks in _slot_tracks(motion):
                    _key(tracks, old, name)
                for folder in spine_order.folders(motion):
                    _listed(folder, "slots", old, name)
                    for frame in folder["keys"]:
                        for offset in frame.get("offsets", ()):
                            _replace(offset, "slot", old, name)
                for frame in motion.get(spine_order.field(motion), ()):
                    for offset in frame.get("offsets", ()):
                        _replace(offset, "slot", old, name)
            self.slot_names = {s: name if v == old else v for s, v in self.slot_names.items()}
        else:
            for motion in self.animations.values():
                _key(motion.get("ik", {}), old, name)
            if isinstance(self.document.get("skins"), list):
                for skin in self.document["skins"]:
                    _listed(skin, "ik", old, name)
        table[old]["name"] = name
        if kind == "bone":
            self.bones = {b["name"]: b for b in self.document["bones"]}
        if kind == "slot":
            self.slots = {s["name"]: s for s in self.document["slots"]}
        self.focus = kind, name

    @_building
    def add_bone(self, name, parent, *, length=0., x=0., y=0., rotation=0.):
        name = _fresh(name, self.bones)
        values = dict(length=length, x=x, y=y, rotation=rotation)
        if parent not in self.bones or length < 0 or any(abs(_number(v, k)) > 1e7 for k, v in values.items()):
            raise Error("Choose a parent and finite coordinates with nonnegative length.")
        row = self.bones[name] = dict(name=name, parent=parent, **values)
        self.document["bones"].append(row)
        self.focus = "bone", name
        return name

    @_building
    def reparent(self, name, parent, *, preserve=True):
        if name not in self.bones or parent not in self.bones or not self.bones[name].get("parent"):
            raise Error("The root bone must stay at the root.")
        row = self.bones[name]
        if row["parent"] == parent:
            raise Error("Choose another parent.")
        branch = _descendants(self.bones, name)
        if parent in branch:
            raise Error("A bone cannot be parented to its own branch.")
        if preserve:
            local = setup_world(self.bones, name).relative(setup_world(self.bones, parent))
            local.apply(row)
        row["parent"] = parent
        order = list(self.bones)
        if order.index(parent) > order.index(name):
            # Move the complete branch behind its new parent. The relative order
            # of all other bones, including constraint targets, is unchanged.
            other = [b for b in order if b not in branch]
            pos = other.index(parent) + 1
            other[pos:pos] = [b for b in order if b in branch]
            _remap_weights(self.document, order, other)
            self.bones = {b: self.bones[b] for b in other}
            self.document["bones"] = list(self.bones.values())
        for kind, c in constraints(self.document):
            if kind == "ik" and (branch.intersection(c["bones"]) or c["target"] in branch):
                _check_ik(self.bones, c["bones"], c["target"])
        self.focus = "bone", name

    @_building
    def add_slot(self, name, bone, *, region="", skin="default", attachment="", blend="normal"):
        name = _fresh(name, self.slots)
        if bone not in self.bones or blend not in ("normal", "additive", "multiply", "screen"):
            raise Error("Choose a bone and a blend mode.")
        row = self.slots[name] = dict(name=name, bone=bone, blend=blend)
        self.document.setdefault("slots", []).append(row)
        if region:
            self.attach(name, region, skin=skin, attachment=attachment)
        self.focus = "slot", name
        return name

    @_building
    def attach(self, slot, region, *, skin="default", attachment="", select=True):
        if slot not in self.slots or region not in self.regions:
            raise Error("Choose an atlas region and an existing slot.")
        data = self.document.setdefault("skins", [])
        if isinstance(data, list):
            row = next((s for s in data if s.get("name") == skin), None)
            if row is None:
                if skin != "default":
                    raise Error(f"Missing skin: {skin}")
                row = {"name": "default"}
                data.insert(0, row)
            table = row.setdefault("attachments", {})
        else:
            table = data.setdefault(skin, {})
        items = table.setdefault(slot, {})
        key = _fresh(attachment or region, items)
        width, height = self.regions[region]
        items[key] = {"type": "region", "path": region, "width": width, "height": height}
        if select:
            self.slots[slot]["attachment"] = key
        self.focus = "slot", slot

    @_building
    def bind(self, slot, bone, blend):
        if slot not in self.slots or bone not in self.bones or blend not in ("normal", "additive", "multiply", "screen"):
            raise Error("Choose a slot, a bone and a blend mode.")
        self.slots[slot].update(bone=bone, blend=blend)
        self.focus = "slot", slot

    @_building
    def add_ik(self, name, tip, target, *, two=False, mix=1., positive=True):
        name = _fresh(name, {c["name"] for k, c in constraints(self.document) if k == "ik"})
        if tip not in self.bones or not 0. <= _number(mix, "mix") <= 1.:
            raise Error("Choose an IK bone and a mix from 0 to 1.")
        chain = [self.bones[tip].get("parent"), tip] if two else [tip]
        _check_ik(self.bones, chain, target)
        row = dict(name=name, bones=chain, target=target, mix=mix, bendPositive=bool(positive))
        if self.version.startswith("4.3."):
            row["type"] = "ik"
            self.document.setdefault("constraints", []).append(row)
        else:
            row["order"] = sum(1 for _ in constraints(self.document))
            self.document.setdefault("ik", []).append(row)
        self.focus = "ik", name

    @_building
    def remove(self, kind, name):
        data = self.document
        if kind == "bone":
            if name not in self.bones or not self.bones[name].get("parent"):
                raise Error("Cannot remove the root bone.")
            used = any((name in row.get(field, ()) if many else name == row.get(field)) for many, row, field in _bone_refs(data))
            if used or any(name in m.get("bones", {}) for m in self.animations.values()):
                raise Error("This bone still has children, slots, skin, constraint or animation references.")
            remaining = [b for b in self.bones if b != name]
            _remap_weights(data, list(self.bones), remaining)
            self.focus = "bone", self.bones.pop(name)["parent"]
            data["bones"] = list(self.bones.values())
            self.bone_names = {b: v for b, v in self.bone_names.items() if v != name}
        elif kind == "slot" and name in self.slots:
            if any(row.get(field) == name for row, field in _slot_refs(data)):
                raise Error("A path, linked mesh or clipping attachment uses this slot.")
            remaining = [s for s in self.slots if s != name]
            for motion in self.animations.values():
                if (any(name in tracks for tracks in _slot_tracks(motion))
                        or any(name in f["slots"] for f in spine_order.folders(motion))):
                    raise Error("The slot still has animation tracks or belongs to a draw order folder.")
                for frame in motion.get(spine_order.field(motion), ()):
                    order = spine_order.decode_draw_order(frame, list(self.slots))
                    order.remove(name)
                    frame["offsets"] = spine_order.encode_draw_order(order, remaining)
            for table in skins(data).values():
                table.pop(name, None)
            self.focus = "bone", self.slots.pop(name)["bone"]
            data["slots"] = list(self.slots.values())
            self.slot_names = {s: v for s, v in self.slot_names.items() if v != name}
        elif kind == "ik":
            if (any(name in m.get("ik", {}) for m in self.animations.values())
                    or isinstance(data.get("skins"), list) and any(name in skin.get("ik", ()) for skin in data["skins"])):
                raise Error("A skin or animation uses this IK constraint.")
            row = next((c for k, c in constraints(data) if k == "ik" and c["name"] == name), None)
            if row is None:
                raise Error("Unknown IK constraint.")
            data["constraints" if row.get("type") == "ik" else "ik"].remove(row)
            if "order" in row or not self.version.startswith("4.3."):
                for _, item in constraints(data):
                    if item.get("order", 0) > row.get("order", 0):
                        item["order"] -= 1
            self.focus = "bone", row["bones"][-1]
        else:
            raise Error("Choose a bone, slot or IK constraint.")

    def commit(self, session):
        if self.failed:
            raise Error("An earlier change failed. Discard this proposal.")
        if self.revision != session._revision:
            raise Error("The document has changed. Open the rig again.")
        if self.document == session.document:
            raise Error("The rig is unchanged.")
        changed = {n for n, m in self.animations.items() if session.document.get("animations", {}).get(n) != m}

        def apply():
            session.project.document = clone_json(self.document)
            session.project.modified.update(changed)

        session._change(apply)
