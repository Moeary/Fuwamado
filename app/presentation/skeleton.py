"""A Spine document's bones, slots and tracks as the editor shows them, without a UI framework."""
from __future__ import annotations

import copy
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from ..studio.spine_pose import BONE_ACTIVE, BONE_IK_TARGET, SpineBone
from ..studio.spine_sequence import Sequence as ImageSequence
from . import curves

FK, IK, TARGET, CONSTRAINED = "fk", "ik", "target", "constrained"
ALL = "all"
CHANNELS = ("rotate", "translate", "scale", "shear")
SINGLE_CHANNELS = ("translatex", "translatey", "scalex", "scaley", "shearx", "sheary")  # Spine 4.x
BONE, SLOT = "bone", "slot"


def constraints(document: Mapping, kind: str):
    """Spine 4.3 stores ordered constraints together instead of in type-specific lists."""
    yield from document.get(kind, ())
    yield from (c for c in document.get("constraints", ()) if c.get("type") == kind)


def bone_kinds(document: Mapping) -> dict[str, str]:
    """What moves each bone: itself, an IK chain (or it is the target of one) or another constraint."""
    kinds = {b["name"]: FK for b in document["bones"]}
    for group, kind in (("transform", CONSTRAINED), ("path", CONSTRAINED), ("physics", CONSTRAINED), ("ik", IK)):
        for constraint in constraints(document, group):
            kinds.update((b, kind) for b in constraint.get("bones", ()) if b in kinds)
            if constraint.get("bone") in kinds:
                kinds[constraint["bone"]] = kind
    kinds.update((c["target"], TARGET) for c in constraints(document, "ik") if c.get("target") in kinds)
    return kinds


def shown_bones(kinds: Mapping[str, str], wanted: str) -> dict[str, str]:
    """The bones a filter keeps: all, or those of one kind; IK targets belong to IK."""
    return {b: k for b, k in kinds.items() if wanted == ALL or k == wanted or (k == TARGET and wanted == IK)}


def ik_links(document: Mapping) -> list[tuple[str, str]]:
    """(last bone of the chain, target) of the constraints that act in the setup pose."""
    return [(c["bones"][-1], c["target"]) for c in constraints(document, "ik") if c.get("bones") and c.get("target") and c.get("mix", 1) > 0]


def posed_bones(document: Mapping, rows: Sequence[Sequence], local: Mapping[str, Mapping[str, float]]) -> list[SpineBone]:
    """Bones for picking and dragging: world matrices from the renderer, local values from the keys (``local``)."""
    order = {b["name"]: i for i, b in enumerate(document["bones"])}
    kinds = bone_kinds(document)
    bones = []
    for index, (bone, row) in enumerate(zip(document["bones"], rows, strict=False)):
        name, (x, y, a, b, c, d, active) = bone["name"], row
        moved = local.get(name, {})
        flags = (BONE_ACTIVE if active else 0) | (BONE_IK_TARGET if kinds[name] == TARGET else 0)
        bones.append(SpineBone(
            index, name, order.get(bone.get("parent"), -1), flags, bone.get("length", 0.0),
            bone.get("x", 0.0) + moved.get("x", 0.0), bone.get("y", 0.0) + moved.get("y", 0.0),
            bone.get("rotation", 0.0) + moved.get("rotation", 0.0), bone.get("scaleX", 1.0), bone.get("scaleY", 1.0),
            bone.get("shearX", 0.0), bone.get("shearY", 0.0), a, b, c, d, x, y))
    return bones


@dataclass(frozen=True, slots=True)
class Row:
    kind: str  # BONE or SLOT
    name: str
    depth: int
    parent: bool = False  # something hangs below it


def tree(document: Mapping, *, closed: Collection[str] = (), search: str = "") -> list[Row]:
    """The bones with the slots they carry. A search gives a flat list of matches."""
    if words := search.casefold().split():
        found = [Row(BONE, b["name"], 0) for b in document["bones"]] + [Row(SLOT, s["name"], 0) for s in document.get("slots", ())]
        return [r for r in found if all(w in r.name.casefold() for w in words)]
    children: dict[str | None, list[tuple[str, str]]] = {}
    for slot in document.get("slots", ()):
        children.setdefault(slot["bone"], []).append((SLOT, slot["name"]))
    for bone in document["bones"]:
        children.setdefault(bone.get("parent"), []).append((BONE, bone["name"]))
    rows: list[Row] = []
    pending = [(BONE, b["name"], 0) for b in reversed(document["bones"]) if not b.get("parent")]
    while pending:
        kind, name, depth = pending.pop()
        below = children.get(name, ()) if kind == BONE else ()
        rows.append(Row(kind, name, depth, bool(below)))
        if name not in closed or kind == SLOT:
            pending.extend((k, n, depth + 1) for k, n in reversed(below))
    return rows


def parents(document: Mapping, bone: str) -> list[str]:
    """The bones above one, nearest first."""
    above = {b["name"]: b.get("parent") for b in document["bones"]}
    found = []
    while (bone := above.get(bone)) is not None:
        found.append(bone)
    return found


def slots_below(document: Mapping, bone: str) -> list[str]:
    """The slots on a bone and on all bones below it."""
    under = {bone}
    for item in document["bones"]:  # a parent always comes before its children
        if item.get("parent") in under:
            under.add(item["name"])
    return [s["name"] for s in document.get("slots", ()) if s["bone"] in under]


def region_users(document: Mapping, region: str, skin: str | tuple[str, ...] = "") -> list[tuple[str, str]]:
    """Only the last active skin supplying an attachment determines its atlas region."""
    raw = document.get("skins", {})
    skins = [(s.get("name"), s.get("attachments", {})) for s in raw] if isinstance(raw, list) else list(raw.items())
    if skin:
        named = dict(skins)
        layers = (skin,) if isinstance(skin, str) else skin
        skins = [(name, named.get(name, {})) for name in ("default", *layers)]
    active = {}
    for i, (_, slots) in enumerate(skins):
        for slot, attachments in (slots or {}).items():
            for attachment, data in (attachments or {}).items():
                data = data if isinstance(data, dict) else {}
                match = (data.get("path") or data.get("name") or attachment) == region
                if "sequence" in data:
                    try:
                        match = ImageSequence.read(data, attachment, "").contains(region)
                    except ValueError:
                        match = False
                active[slot, attachment, 0 if skin else i] = match
    return [(slot, attachment) for (slot, attachment, _), match in active.items() if match]


def shared_curves(frames: Iterable[dict], before: Sequence[dict]) -> list[dict]:
    """Spine 3.8 keeps one curve per key: whichever channel's handles were dragged counts for all."""
    old = {round(f["time"], 6): f.get("bezier", {}) for f in before}
    result = []
    for frame in frames:
        frame = copy.deepcopy(frame)
        if (bezier := frame.get("bezier")) and len(bezier) > 1:
            known = old.get(round(frame["time"], 6), {})
            points = next((p for c, p in bezier.items() if p != known.get(c, curves.EASE)), next(iter(bezier.values())))
            frame["bezier"] = {channel: list(points) for channel in bezier}
        result.append(frame)
    return result
