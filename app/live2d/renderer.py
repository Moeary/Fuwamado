"""flet-anim's Live2D renderer with a few more commands; it runs in the player's own process."""
from __future__ import annotations

import ctypes
from collections import Counter

from flet_anim.live2d import renderer as base
from flet_anim.live2d._native import F
from OpenGL import GL
from PIL import Image, ImageDraw

SELECTED, RELATED = "#FFD166", "#FF9F43"
DASH = 7  # pixels


def boundary(triangles) -> list[tuple[int, int]]:
    """The edges only one triangle has: the outline of a mesh and of its holes."""
    edges = Counter(tuple(sorted(edge)) for a, b, c in triangles for edge in ((a, b), (b, c), (c, a)))
    return [edge for edge, count in edges.items() if count == 1]


class Renderer(base.Renderer):
    def __init__(self, *args, **options):
        self._opacity_factors: dict[int, float] = {}
        self._outlines: tuple[list[str], list[str]] = ([], [])
        self._edges: dict[str, list[tuple[int, int]]] = {}
        super().__init__(*args, **options)
        self._defaults = self.model._core.array(self.model._model, "ParameterDefaultValues", F)
        draw = self.model.draw

        def draw_faded(matrix) -> None:
            # Core has just written the opacities of this pose; the SDK's renderer reads them while drawing.
            for index, factor in self._opacity_factors.items():
                self.model._alpha[index] *= factor
            draw(matrix)

        self.model.draw = draw_faded

    def command(self, name, *args):
        if name == "drawables":
            self._opacity_factors = {self._drawables[i]: max(0.0, min(1.0, float(v))) for i, v in args[0].items()
                                     if i in self._drawables}
        elif name == "pose":
            self._set_pose(*args)
        elif name == "outlines":
            self._outlines = tuple([i for i in ids if i in self._drawables] for ids in args)
            self.highlight = next((i for ids in self._outlines for i in ids), None)  # asks for paint_overlay
        elif name == "texture":
            self._replace_texture(*args)
        else:
            return super().command(name, *args)
        return None

    def _set_pose(self, values: dict[str, float]) -> None:
        """What a motion would have set: expressions, blinking, breathing and physics still act on top of it.

        The bridge starts every frame from the pose it saved last, and saves one only when it resets the
        parameters, so for that moment the pose stands in for the model's defaults.
        """
        order, defaults = self._order, self._defaults
        kept = {}
        for identifier, value in values.items():
            if (index := order.get(identifier)) is not None:
                kept[index] = defaults[index]
                low, high, _default = self.info["parameters"][identifier]
                defaults[index] = max(low, min(high, float(value)))
        try:
            self.model.reset_parameters()
        finally:
            for index, value in kept.items():
                defaults[index] = value

    def _replace_texture(self, index: int, path: str) -> None:
        new = base._upload(path)
        old, self._textures[index] = self._textures[index], new
        self.model._fc.fc_texture(self.model._handle, index, ctypes.c_uint(new))
        GL.glDeleteTextures([old])

    def draw(self, delta):
        state = super().draw(delta)
        if self.physics or self.auto_blink or self.auto_breath or self.expression:
            state["values"] = self.get_parameters()  # differs from the pose that was set
        return state

    def _outline(self, identifier: str) -> list[tuple[int, int]]:
        if identifier not in self._edges:
            self._edges[identifier] = boundary(self.model.triangles(self._drawables[identifier]).tolist())
        return self._edges[identifier]

    def paint_overlay(self, buffer) -> None:
        image = Image.frombytes("RGBA", (self.width, self.height), bytes(buffer))
        draw = ImageDraw.Draw(image)
        stroke = max(1, round(min(self.width, self.height) / 400))
        for ids, color, dashed in ((self._outlines[1], RELATED, True), (self._outlines[0], SELECTED, False)):
            for identifier in ids:
                points = self._vertices(self._drawables[identifier])
                for a, b in self._outline(identifier):
                    _line(draw, points[a], points[b], color, stroke, dashed)
        buffer[:] = image.tobytes()


def _line(draw, start, end, color: str, width: int, dashed: bool) -> None:
    if not dashed:
        draw.line((start, end), fill=color, width=width)
        return
    length = ((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2) ** 0.5
    steps = max(1, round(length / DASH))
    for step in range(0, steps, 2):
        p, q = step / steps, min(1.0, (step + 1) / steps)
        draw.line(((start[0] + (end[0] - start[0]) * p, start[1] + (end[1] - start[1]) * p),
                   (start[0] + (end[0] - start[0]) * q, start[1] + (end[1] - start[1]) * q)), fill=color, width=width)
