"""Tessellate a region in its untrimmed UV space, preserving the rendered rectangle."""
from __future__ import annotations

import math
from dataclasses import dataclass

from ..core.spine_geometry import Attachment
from ..studio.animation_editing import AnimationEditingError
from ..studio.editor_session import clone_json
from .spine_region import Placement, region


def _layout(nx, ny):
    def border():
        yield from ((x, 0) for x in range(nx))
        yield from ((nx, y) for y in range(ny))
        yield from ((x, ny) for x in range(nx, 0, -1))
        yield from ((0, y) for y in range(ny, 0, -1))

    if not all(type(n) is int and 1 <= n <= 48 for n in (nx, ny)):
        raise AnimationEditingError("Choose 1 to 48 rows and columns.")
    points = list(border())
    hull = len(points)
    points.extend((x, y) for y in range(1, ny) for x in range(1, nx))
    index = {p: i for i, p in enumerate(points)}
    triangles = []
    for y in range(ny):
        for x in range(nx):
            a, b = index[x, y], index[x + 1, y]
            c, d = index[x + 1, y + 1], index[x, y + 1]
            triangles.extend((a, d, c, c, b, a) if (x + y) % 2 else (a, d, b, b, d, c))
    return hull, points, triangles


@dataclass(frozen=True)
class Grid:
    target: Attachment
    data: dict

    @classmethod
    def make(cls, session, ref, nx, ny):
        hull, points, triangles = _layout(nx, ny)
        row = region(session.document, ref)
        if row.get("sequence"):
            raise AnimationEditingError("A region sequence needs frame-specific UVs.")
        path = row.get("path") or row.get("name") or ref.name
        regions = [r["region"] for r in session.atlas_regions() if r["name"] == path]
        if len(regions) != 1:
            raise AnimationEditingError(f"Expected one atlas region for {path}.")
        atlas = regions[0]
        original_w, original_h = atlas.original_size
        width, height = atlas.logical_size
        f = Placement.read(session.document, ref).fields
        sx, sy = f["width"] * f["scaleX"], f["height"] * f["scaleY"]
        if not sx or not sy or min(original_w, original_h, width, height) <= 0:
            raise AnimationEditingError("Expected a visible, nonempty rectangle.")
        uvs, vertices = [], []
        angle = math.radians(f["rotation"])
        a, c = math.cos(angle), math.sin(angle)
        for i, j in points:
            u = (atlas.offset_x + width * i / nx) / original_w
            v = (atlas.offset_top + height * j / ny) / original_h
            x, y = (u - .5) * sx, (.5 - v) * sy
            uvs.extend((u, v))
            vertices.extend((f["x"] + x * a - y * c, f["y"] + x * c + y * a))
        fields = {k: v for k, v in row.items() if k not in ("x", "y", "rotation", "scaleX", "scaleY")}
        fields.update(type="mesh", vertices=vertices, uvs=uvs, triangles=triangles, hull=hull)
        return cls(ref, fields)

    def apply(self, document):
        row = region(document, self.target)
        row.clear()
        row.update(self.data)

    def preview(self, session):
        result = clone_json(session.document)
        self.apply(result)
        return result

    def commit(self, session):
        session._change(lambda: self.apply(session.document))

    def overlay(self):
        return {"slot": self.target.slot, "name": self.data.get("name") or self.target.name,
                "indices": self.data["triangles"], "count": len(self.data["uvs"]) // 2, "token": -1}
