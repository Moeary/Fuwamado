"""Resolve indexed Spine surfaces. Geometry and deformation timelines can come from different skins."""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..studio.animation_editing import AnimationEditingError, _number


@dataclass(frozen=True, slots=True)
class Matrix:
    x: float
    y: float
    a: float
    b: float
    c: float
    d: float

    def local(self, point):
        det = self.a * self.d - self.b * self.c
        if abs(det) < 1e-9 or not math.isfinite(det):
            raise AnimationEditingError("Cannot move artwork on a collapsed bone.")
        x, y = point[0] - self.x, point[1] - self.y
        return (x * self.d - y * self.b) / det, (y * self.a - x * self.c) / det

    def world(self, point):
        x, y = point
        return self.x + x * self.a + y * self.b, self.y + x * self.c + y * self.d

    @classmethod
    def setup(cls, bone):
        """The two (possibly sheared or reflected) setup axes in parent space."""
        if bone.get("inherit", bone.get("transform", "normal")).lower() != "normal":
            raise AnimationEditingError(f"Nonstandard inheritance on {bone['name']}. Disable ‘keep setup position’ to use local values.")
        x = math.radians(bone.get("rotation", 0) + bone.get("shearX", 0))
        y = math.radians(bone.get("rotation", 0) + bone.get("shearY", 0) + 90)
        sx, sy = bone.get("scaleX", 1.), bone.get("scaleY", 1.)
        return cls(bone.get("x", 0.), bone.get("y", 0.), sx * math.cos(x), sy * math.cos(y), sx * math.sin(x), sy * math.sin(y))

    def compose(self, child):
        return Matrix(*self.world((child.x, child.y)), self.a * child.a + self.b * child.c,
                      self.a * child.b + self.b * child.d, self.c * child.a + self.d * child.c, self.c * child.b + self.d * child.d)

    def relative(self, parent):
        origin = parent.local((self.x, self.y))
        inverse = Matrix(0., 0., parent.a, parent.b, parent.c, parent.d)
        a, c = inverse.local((self.a, self.c))
        b, d = inverse.local((self.b, self.d))
        return Matrix(*origin, a, b, c, d)

    def apply(self, bone):
        """Preserve the original axis signs and approximate angle winding."""
        sx = math.copysign(math.hypot(self.a, self.c), bone.get("scaleX", 1))
        sy = math.copysign(math.hypot(self.b, self.d), bone.get("scaleY", 1))
        if min(abs(sx), abs(sy)) < 1e-9 or max(abs(sx), abs(sy), abs(self.x), abs(self.y)) > 1e8:
            raise AnimationEditingError("Collapsed or out-of-range setup transform.")
        old = bone.get("rotation", 0)
        rotation = math.degrees(math.atan2(self.c / sx, self.a / sx)) - bone.get("shearX", 0)
        shear = math.degrees(math.atan2(self.d / sy, self.b / sy)) - rotation - 90
        bone.update(x=self.x, y=self.y, scaleX=sx, scaleY=sy, rotation=old + math.remainder(rotation - old, 360),
                    shearY=math.remainder(shear, 360))


def setup_world(bones, name):
    """Calculate just this chain, ignoring runtime constraints and animations."""
    chain = []
    while name:
        if name not in bones or len(chain) >= len(bones):
            raise AnimationEditingError("Missing parent or circular bone hierarchy.")
        bone = bones[name]
        chain.append(Matrix.setup(bone))
        name = bone.get("parent")
    result = Matrix(0., 0., 1., 0., 0., 1.)
    for local in reversed(chain):
        result = result.compose(local)
    return result


def weight_color(weight):
    """Cool blue through mint to orange. Stable for both stage handles and the texture map."""
    t = min(2., max(0., 2. * weight))
    colors = ((81, 141, 236), (47, 230, 173), (255, 97, 50))
    i = min(1, int(t))
    return tuple(round(a + (b - a) * (t - i)) for a, b in zip(colors[i], colors[i + 1], strict=True))


def skins(document):
    data = document.get("skins", {})
    if isinstance(data, list):
        return {skin.get("name", "default"): skin.get("attachments", {}) for skin in data}
    return data


@dataclass(frozen=True, slots=True)
class Attachment:
    skin: str
    slot: str
    name: str

    def data(self, table):
        row = table.get(self.skin, {}).get(self.slot, {}).get(self.name)
        if not isinstance(row, dict):
            raise AnimationEditingError(f"Missing attachment: {self.skin}/{self.slot}/{self.name}")
        return row

    def path(self, version, kind="deform"):
        names = (self.skin, self.slot, self.name)
        if version.startswith(("3.", "4.0.")):
            return ("deform", *names)
        return ("attachments", *names, kind)

    def sources(self, table):
        """Spine 4.3 links may cross slot boundaries. Earlier links always share a slot."""
        base, timeline, visited = self, self, set()
        while True:
            if base in visited:
                raise AnimationEditingError("Circular Spine mesh link.")
            visited.add(base)
            data = base.data(table)
            if not (parent := data.get("source") or data.get("parent")):
                break
            slot = data.get("slot", base.slot) if data.get("source") else base.slot
            skin = data.get("skin") or "default"
            if not all(isinstance(v, str) for v in (parent, skin, slot)):
                raise AnimationEditingError("Invalid Spine mesh link.")
            base = Attachment(skin, slot, parent)
            if len(visited) == 1 and data.get("timelines", data.get("deform", True)):
                timeline = base
        return base, timeline


def active(table, layers, slot, name):
    order = (layers,) if isinstance(layers, str) else tuple(layers)
    for skin in reversed(("default", *order)):
        if name in table.get(skin, {}).get(slot, {}):
            return Attachment(skin, slot, name)
    return None


def integer(value, label):
    if not _number(value, label).is_integer():
        raise AnimationEditingError(f"Expected an integer {label}.")
    return int(value)


@dataclass(frozen=True, slots=True)
class Influence:
    bone: int
    position: int  # index of the x coordinate in the original, possibly weighted array
    offset: int  # index of the x displacement in an expanded deform key
    weight: float


@dataclass(frozen=True, slots=True)
class Surface:
    target: Attachment
    source: Attachment
    timeline: Attachment
    display_name: str
    triangles: tuple[int, ...]
    vertices: tuple[tuple[Influence, ...], ...]

    @property
    def size(self):
        return self.vertices[-1][-1].offset + 2

    @property
    def weighted(self):
        return self.vertices[0][0].position != 0

    def overlay(self):
        return {"slot": self.target.slot, "name": self.display_name, "indices": list(self.triangles),
                "count": len(self.vertices)}

    def adjacent(self, selected):
        result = set(selected)
        for i in range(0, len(self.triangles), 3):
            face = self.triangles[i:i + 3]
            if any(v in selected for v in face):
                result.update(face)
        return tuple(sorted(result))

    @classmethod
    def read(cls, document, target):
        table = skins(document)
        source, timeline = target.sources(table)
        displayed = target.data(table).get("name") or target.name
        mesh = source.data(table)
        coords, uv, indices = (mesh.get(k) for k in ("vertices", "uvs", "triangles"))
        if (not all(isinstance(seq, list) for seq in (coords, uv, indices))
                or len(uv) < 6 or len(uv) % 2 or not indices or len(indices) % 3):
            raise AnimationEditingError("Expected a triangle mesh.")
        n = len(uv) // 2
        if n > 65536 or len(indices) > 65536 * 12:
            raise AnimationEditingError("Invalid Spine mesh size.")
        triangles = tuple(integer(i, "vertex index") for i in indices)
        if min(triangles) < 0 or max(triangles) >= n:
            raise AnimationEditingError("Invalid Spine triangle index.")
        bones = {b["name"]: i for i, b in enumerate(document["bones"])}
        parent = next((s["bone"] for s in document["slots"] if s["name"] == target.slot), None)
        if parent not in bones:
            raise AnimationEditingError("Unknown Spine slot bone.")
        for v in coords:
            _number(v, "vertex")
        if len(coords) == len(uv):
            vertices = tuple((Influence(bones[parent], 2 * i, 2 * i, 1.),) for i in range(n))
        else:
            vertices = []
            cursor = offset = 0
            for _ in range(n):
                count = integer(coords[cursor], "influence count") if cursor < len(coords) else 0
                cursor += 1
                if count <= 0 or cursor + 4 * count > len(coords):
                    raise AnimationEditingError("Incomplete weighted vertex.")
                point = []
                for _ in range(count):
                    bone, weight = integer(coords[cursor], "bone index"), coords[cursor + 3]
                    if not 0 <= bone < len(bones) or weight < 0:
                        raise AnimationEditingError("Invalid Spine bone or weight.")
                    point.append(Influence(bone, cursor + 1, offset, weight))
                    cursor += 4
                    offset += 2
                vertices.append(tuple(point))
            if cursor != len(coords):
                raise AnimationEditingError("Unexpected trailing mesh weights.")
        return cls(target, source, timeline, displayed, triangles, tuple(vertices))

    def move(self, bones, shifts, *, setup=False):
        """Distribute a world-space delta over all influences without changing weights.

        For linear transforms M and weights w solve sum(w M d) = shift
        with minimal weighted local movement. The same formula works for a
        single unweighted vertex and for reflected or sheared bone matrices.
        """
        moves = {}
        for index, (dx, dy) in shifts.items():
            if not 0 <= index < len(self.vertices):
                raise AnimationEditingError("Unknown mesh vertex.")
            entries = self.vertices[index]
            xx = xy = yy = 0.
            for item in entries:
                if item.bone >= len(bones):
                    raise AnimationEditingError("Wait for the bone pose before editing the mesh.")
                a, b, c, d = bones[item.bone][2:6]
                xx += item.weight * (a * a + b * b)
                xy += item.weight * (a * c + b * d)
                yy += item.weight * (c * c + d * d)
            det = xx * yy - xy * xy
            if det <= max(1e-20, xx * yy * 1e-12):
                raise AnimationEditingError("Cannot move a vertex with a collapsed bone transform.")
            u, v = (yy * dx - xy * dy) / det, (xx * dy - xy * dx) / det
            for item in entries:
                if not item.weight:
                    continue
                a, b, c, d = bones[item.bone][2:6]
                start = item.position if setup else item.offset
                moves[start] = _number(a * u + c * v, "vertex X")
                moves[start + 1] = _number(b * u + d * v, "vertex Y")
        return moves
