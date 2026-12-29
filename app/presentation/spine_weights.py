"""Paint and redistribute Spine influences while preserving the bind pose and deform deltas."""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from ..core.spine_geometry import Attachment, Matrix, Surface, skins
from ..studio.animation_editing import AnimationEditingError, _number
from ..studio.editor_session import clone_json
from .spine_mesh import _assign, _dense, _pack, timeline

TINY = 1e-7


def normalized(weights):
    kept = {k: v for k, v in weights.items() if _number(v, "weight") > TINY}
    total = sum(kept.values())
    if total <= 0:
        raise AnimationEditingError("At least one bone must influence each vertex.")
    return {k: v / total for k, v in kept.items()}


def set_value(original, bone, value, fallback):
    value = min(1., max(0., _number(value, "weight")))
    if abs(value - original.get(bone, 0.)) < TINY:
        return original
    other = {k: v for k, v in original.items() if k != bone and v > TINY}
    if not other and value < 1.:
        if bone == fallback:
            return original
        other = {fallback: 1.}
    amount = sum(other.values()) or 1.
    return normalized({**{k: v * (1 - value) / amount for k, v in other.items()}, bone: value})


def _mix(original, new, fraction):
    return normalized({k: original.get(k, 0.) * (1 - fraction) + new.get(k, 0.) * fraction
                       for k in dict.fromkeys((*original, *new))})


def _gap2(x, y, a, b):
    ux, uy = b[0] - a[0], b[1] - a[1]
    vx, vy = x - a[0], y - a[1]
    length = ux * ux + uy * uy
    t = max(0., min(1., (vx * ux + vy * uy) / length)) if length else 0.
    return (vx - t * ux) ** 2 + (vy - t * uy) ** 2


@dataclass(frozen=True)
class Binding:
    surface: Surface
    vertices: list
    transforms: tuple
    reference: dict
    revision: int

    def _space(self, index):
        matrix = self.transforms[index]
        if matrix is None:
            raise AnimationEditingError("An affected bone is inactive. Activate its skin first.")
        return matrix

    def coordinates(self, index, weights, *, deform=None):
        """Retain existing local coordinates, compensate a residual in bind space.

        A new influence starts at the original blended point. Reproject the
        resulting world-space residual onto each target with its own inverse.
        For displacement keys use just the linear part of each matrix.
        """
        old = self.surface.vertices[index]
        if weights is None:
            for v in old:
                x, y = (self.vertices[v.position:v.position + 2] if deform is None else deform[v.offset:v.offset + 2])
                yield v.bone, x, y, v.weight
            return

        def matrix(i):
            m = self._space(i)
            return m if deform is None else replace(m, x=0., y=0.)

        previous = {}
        x = y = 0.
        for v in old:
            local = self.vertices[v.position:v.position + 2] if deform is None else deform[v.offset:v.offset + 2]
            previous[v.bone] = local
            u, w = matrix(v.bone).world(local)
            x += u * v.weight
            y += w * v.weight
        desired = {}
        du, dv = x, y
        for i, weight in weights.items():
            m = matrix(i)
            px, py = desired[i] = m.world(previous[i]) if i in previous else (x, y)
            du -= weight * px
            dv -= weight * py
        for i, weight in weights.items():
            px, py = desired[i]
            a, b = matrix(i).local((px + du, py + dv))
            yield i, _number(a, "vertex x"), _number(b, "vertex y"), weight

    def rewrite(self, updates):
        vertices = []
        for i in range(len(self.surface.vertices)):
            row = list(self.coordinates(i, updates.get(i)))
            vertices.append(len(row))
            for item in row:
                vertices.extend(item)
        tracks = {}
        for key, rows in self.reference.items():
            output = []
            for frame in rows:
                values = _dense(frame, self.surface.size)
                moved, offsets = dict(frame), []
                for i in range(len(self.surface.vertices)):
                    for _bone, x, y, _weight in self.coordinates(i, updates.get(i), deform=values):
                        offsets.extend((x, y))
                _pack(moved, offsets)
                output.append(moved)
            tracks[key] = output
        return Rebind(self.surface.source, vertices, tracks, self.revision)


@dataclass(frozen=True)
class Rebind:
    target: Attachment
    vertices: list
    tracks: dict
    revision: int

    def check(self, session):
        if self.revision != session._revision:
            raise AnimationEditingError("The mesh changed. Reopen weights.")

    def apply(self, session, document):
        self.target.data(skins(document))["vertices"] = self.vertices
        for (animation, reference), frames in self.tracks.items():
            _assign(document["animations"][animation], reference.path(session.project.version), frames)

    def preview(self, session):
        self.check(session)
        draft = clone_json(session.document)
        self.apply(session, draft)
        return draft

    def commit(self, session):
        self.check(session)

        def operation():
            self.apply(session, session.document)
            session.project.modified.update(name for name, _ref in self.tracks)
        session._change(operation)


def _deforms(session, table, source):
    for skin, entries in table.items():
        for slot, items in entries.items():
            for name, item in items.items():
                key = Attachment(skin, slot, name)
                if key != source:
                    if not (item.get("source") or item.get("parent")) or key.sources(table)[0] != source:
                        continue
                for animation in session.animation_names:
                    if frames := timeline(session, animation, key):
                        yield (animation, key), frames

class Brush:
    """The editable state contains only changed vertices. One stroke is one undo step."""
    def __init__(self, session, surface, bones):
        document = session.document
        self.surface = surface
        self.names = tuple(b["name"] for b in document["bones"])
        if len(self.names) != len(bones):
            raise AnimationEditingError("Missing setup transforms.")
        transforms = tuple(Matrix(*row[:6]) if row[6] else None for row in bones)
        table = skins(document)
        mesh = surface.source.data(table)
        if not surface.weighted:
            parent = session.slot(surface.target.slot)["bone"]
            if parent != session.slot(surface.source.slot)["bone"]:
                raise AnimationEditingError("A rigid linked mesh belongs to a different bone.")
            for slot_map in table.values():
                for slot, records in slot_map.items():
                    if slot == surface.source.slot:
                        continue
                    for row in records.values():
                        if (row.get("source") == surface.source.name and row.get("slot") == surface.source.slot
                                and session.slot(slot)["bone"] != parent):
                            raise AnimationEditingError("A different bone owns another copy of this rigid mesh.")
        self.binding = Binding(surface, mesh["vertices"], transforms,
                               dict(_deforms(session, table, surface.source)), session._revision)
        self.parent = self.names.index(session.slot(surface.source.slot)["bone"])
        self.original = [{v.bone: v.weight for v in row} for row in surface.vertices]
        if any(len(old) != len(row) for old, row in zip(self.original, surface.vertices, strict=True)):
            raise AnimationEditingError("Duplicate influence within a vertex.")
        self.uvs = tuple(zip(mesh["uvs"][::2], mesh["uvs"][1::2], strict=True))
        self.adjacent = [set() for _ in self.uvs]
        for p in range(0, len(surface.triangles), 3):
            a, b, c = surface.triangles[p:p + 3]
            for i in (a, b, c):
                self.adjacent[i].update((a, b, c))
        self.changed = {}
        self.history, self.future = [], []
        self.strokes = {}
        self.cursor = None
        self.hot = 0

    def row(self, i):
        return self.changed.get(i, self.original[i])

    def weights(self, bone):
        return [self.row(i).get(bone, 0.) for i in range(len(self.original))]

    def commit(self, rows):
        before = {i: self.row(i) for i, row in rows.items() if row != self.row(i)}
        if not before:
            return False
        self.history = [*self.history[-39:], before]
        self.future.clear()
        self._set(rows)
        return True

    def _set(self, rows):
        for i, row in rows.items():
            if row == self.original[i]:
                self.changed.pop(i, None)
            else:
                self.changed[i] = row

    def undo(self, redo=False):
        past, future = (self.future, self.history) if redo else (self.history, self.future)
        if past:
            change = past.pop()
            future.append({i: self.row(i) for i in change})
            self._set(change)

    def _smooth(self, i, fraction):
        values = {}
        adjacent = self.adjacent[i]
        for j in adjacent:
            for k, v in self.row(j).items():
                values[k] = values.get(k, 0.) + v / len(adjacent)
        return _mix(self.row(i), values, fraction) if adjacent else self.row(i)

    def edit(self, amounts, bone, mode, strength):
        if (not 0 <= bone < len(self.names) or self.binding.transforms[bone] is None or
                not 0 <= _number(strength, "strength") <= 1):
            raise AnimationEditingError("Choose an active bone and a valid weight.")
        result = {}
        for i, alpha in amounts.items():
            old = self.row(i)
            if not 0 < alpha <= 1:
                continue
            if mode == "smooth":
                row = self._smooth(i, strength * alpha)
            elif mode == "reset":
                row = self.original[i]
            elif mode == "prune":
                limit = 4
                row = normalized(dict(sorted(old.items(), key=lambda item: -item[1])[:limit]))
            else:
                value = old.get(bone, 0.)
                if mode == "set":
                    value += (strength - value) * alpha
                elif mode in ("add", "erase"):
                    value += strength * alpha * (1 if mode == "add" else -1)
                else:
                    raise AnimationEditingError("Unknown weight brush.")
                row = set_value(old, bone, value, self.parent)
            if len(row) > 32 and len(row) > len(old):
                raise AnimationEditingError("Too many influences. Prune this vertex before adding more.")
            if row != old:
                result[i] = row
        return self.commit(result)

    def sample(self, points, xy):
        self.hot = min(range(len(points)), key=lambda i: math.dist(points[i], xy))

    def stroke(self, points, xy, radius, allowed=(), *, start=False):
        if start:
            self.strokes = {}
            self.cursor = None
        first = self.cursor or xy
        self.cursor = xy
        for i in allowed or range(len(points)):
            distance = math.sqrt(_gap2(*points[i], first, xy))
            if distance < radius:
                t = 1 - (distance / radius) ** 2
                self.strokes[i] = max(self.strokes.get(i, 0.), t * t)

    def finish(self, bone, mode, strength):
        amounts, self.strokes, self.cursor = self.strokes, {}, None
        return self.edit(amounts, bone, mode, strength)

    def proposal(self):
        if not self.changed:
            raise AnimationEditingError("No weights changed.")
        return self.binding.rewrite(self.changed)
