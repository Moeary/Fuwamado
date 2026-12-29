"""Track one texture point using Cubism Core. No deformer or moc data is rewritten."""
from __future__ import annotations

import math
from contextlib import contextmanager
from dataclasses import dataclass

from .animation_editing import AnimationEditingError
from .live2d_selection import barycentric, triangle_indices


@dataclass(frozen=True)
class Anchor:
    drawable: str
    indices: tuple[int, int, int]
    weights: tuple[float, float, float]

    @classmethod
    def pick(cls, scene, point):
        visible = scene.hit_point(point)
        by_name = {d["id"]: d for d in scene.drawables}
        for name in visible:
            mesh = by_name[name]
            for indices in triangle_indices(mesh):
                weights = barycentric(point, [mesh["vertices"][i] for i in indices])
                if weights:
                    return cls(name, tuple(indices), weights)
        return None

    def position(self, snapshot):
        vertices = next(d["vertices"] for d in snapshot["drawables"] if d["id"] == self.drawable)
        return tuple(sum(vertices[i][axis] * w for i, w in zip(self.indices, self.weights, strict=True)) for axis in range(2))

    @contextmanager
    def probe(self, model, pose):
        """Read only the triangle and a sparse reference set, restoring all Core values on exit.

        The sampler never survives the synchronous gesture callback. No native
        buffers or partially modified parameters are kept between pointer events.
        """
        pointer, dll = model.model_pointer, model.core.dll
        ids = model.drawable_ids()
        index = ids.index(self.drawable)
        counts = dll.csmGetDrawableVertexCounts(pointer)
        if len(self.indices) != 3 or min(self.indices) < 0 or max(self.indices) >= counts[index]:
            raise AnimationEditingError("The selected mesh changed.")
        canvas = model._read_canvas()
        ppu = canvas["pixels_per_unit"]
        values = dll.csmGetParameterValues(pointer)
        names = dll.csmGetParameterIds(pointer)
        saved = [float(values[i]) for i in range(dll.csmGetParameterCount(pointer))]
        mapping = {names[i].decode("utf-8", errors="replace"): i for i in range(len(saved))}
        nearby = [(i, counts[i] // 2) for i in range(0, len(ids), max(1, len(ids) // 20)) if counts[i] and i != index]
        changed = set()
        base = saved.copy()

        def measure(changes, *, reference=False):
            for i in changed:
                values[i] = base[i]
            changed.clear()
            for name, value in changes.items():
                if not math.isfinite(value):
                    raise AnimationEditingError("Invalid parameter value.")
                i = mapping[name]
                values[i] = value
                changed.add(i)
            dll.csmUpdateModel(pointer)
            vertices = dll.csmGetDrawableVertexPositions(pointer)
            target = vertices[index]
            x, y = 0., 0.
            for i, weight in zip(self.indices, self.weights, strict=True):
                point = target[i]
                x += point.X * weight
                y += point.Y * weight
            xy = (canvas["origin_x"] + ppu * x, canvas["origin_y"] - ppu * y)
            if not all(map(math.isfinite, xy)):
                raise AnimationEditingError("Invalid mesh position.")
            if reference:
                return xy, [(vertices[j][k].X * ppu, -vertices[j][k].Y * ppu) for j, k in nearby]
            return xy

        try:
            for name, i in mapping.items():
                if name in pose:
                    base[i] = values[i] = pose[name]
            yield measure
        finally:
            for i, value in enumerate(saved):
                values[i] = value
            dll.csmUpdateModel(pointer)
