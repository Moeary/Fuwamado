"""flet-anim's Live2D renderer with a few more commands; it runs in the player's own process."""
from __future__ import annotations

import ctypes
import json
from collections import Counter
from pathlib import Path

from flet_anim.live2d import renderer as base
from flet_anim.live2d._native import F
from OpenGL import GL
from PIL import Image, ImageDraw

from ..core.play_window import WindowRenderer
from ..studio import live2d_colors
from ..studio.physics_editing import validate as checked_rig

SELECTED, RELATED = "#FFD166", "#FF9F43"
DASH = 7  # pixels


def boundary(triangles) -> list[tuple[int, int]]:
    """The edges only one triangle has: the outline of a mesh and of its holes."""
    edges = Counter(tuple(sorted(edge)) for a, b, c in triangles for edge in ((a, b), (b, c), (c, a)))
    return [edge for edge, count in edges.items() if count == 1]


class Renderer(WindowRenderer, base.Renderer):
    def __init__(self, *args, **options):
        self._no_rig = False
        self._posed = False
        self._edit_opacity = 1.0
        self._palette, self._color_tracks, self._painted = (), {}, ()
        self._opacity_factors: dict[int, float] = {}
        self._outlines: tuple[list[str], list[str]] = ([], [])
        self._edges: dict[str, list[tuple[int, int]]] = {}
        super().__init__(*args, **options)
        self._original_faces = dict(self._expressions)
        self._loaded_faces = {}
        self._defaults = self.model._core.array(self.model._model, "ParameterDefaultValues", F)
        draw = self.model.draw

        def draw_faded(matrix) -> None:
            # Core has just written the opacities of this pose; the SDK's renderer reads them while drawing.
            for index, factor in self._opacity_factors.items():
                self.model._alpha[index] *= factor
            draw(matrix)

        self.model.draw = draw_faded

    def _advance(self, delta, *, seeking=False):
        enabled = self.physics
        if self._no_rig:
            self.physics = False
        try:
            return self._advance_pose(delta, seeking=seeking)
        finally:
            self.physics = enabled

    def _advance_pose(self, delta, *, seeking=False):
        if self._cameras and not seeking:
            name = f"{self.motion[0]}[{self.motion[1]}]" if self.motion and not self._posed else None
            self._apply_camera(name, self.elapsed)
        pose = super()._advance(delta, seeking=seeking)
        if self._color_tracks and not self._posed:
            self._motion_colors()
        return pose

    def _motion_opacity(self):
        return self._edit_opacity if self._posed else super()._motion_opacity()

    def _show(self, value):
        # The SDK applies channels in numeric order. Assign channel numbers
        # by the requested layer order, irrespective of the model file's order.
        if isinstance(value, (list, tuple)) and len(value) > 1:
            library = self._expressions
            try:
                self._expressions = {**{key: library[key] for key in value}, **library}
                super()._show(value)
            finally:
                self._expressions = library
        else:
            super()._show(value)

    def _library(self, changes):
        library = dict(self._original_faces)
        for name, path in changes.items():
            if path is None:
                library.pop(name, None)
            else:
                library[name] = Path(path)
        if self._expressions == library:
            return
        self._set_expression(None)
        # Reuse the SDK face when undoing an edit or applying a previewed expression.
        fade_in = getattr(self, "_fade_in", {})
        for name, path in self._expressions.items():
            if name in self._faces:
                self._loaded_faces[path] = self._faces.pop(name), self._fades[name], fade_in.get(name, 1.0)
        for name, path in library.items():
            if path in self._loaded_faces:
                self._faces[name], self._fades[name], fade_in[name] = self._loaded_faces[path]
        self._expressions = library
        self.info["expressions"] = list(library)

    def _motion_colors(self):
        name = f"{self.motion[0]}[{self.motion[1]}]" if self.motion else ""
        self._swatches(live2d_colors.values(self._palette, self._color_tracks.get(name, ()), self.elapsed))

    def _swatches(self, rows):
        """Resolve names locally, then make one ordered pass across parts and ArtMeshes."""
        if self._painted == rows:
            return
        ink = {}
        model = None
        for kind, name, *value in rows:
            if kind == "model":
                model = (*value[:3], 1.), tuple(value[3:])
                continue
            slot = (self._parts if kind == "part" else self._drawables).get(name)
            if slot is not None:
                ink[kind, slot] = tuple(value[:3]), tuple(value[3:])
        if model is not None or any(row[0] == "model" for row in self._painted):
            super().command("tint", *(model or (None, None)))
        if self._colors != ink or tuple(self._colors) != tuple(ink):
            # An SDK part recolors its descendants. Clear obsolete targets first,
            # then restore narrower overrides after the parent pass. Calling the
            # one-at-a-time setter for every target would be quadratic.
            for key in self._colors.keys() - ink.keys():
                self.model.color(*key, None, None)
            for kind in ("part", "layer"):
                for (target, index), colors in ink.items():
                    if target == kind:
                        self.model.color(kind, index, *colors)
            self._colors = ink
        self._painted = rows

    def command(self, name, *args):
        if name == "palette":
            self._palette = live2d_colors.read(args[0], 0.)
            self._color_tracks = {key: live2d_colors.read(data) for key, data in args[1].items()}
            self._motion_colors()
        elif name == "swatches":
            self._swatches(args[0])
        elif name == "physics_rig":
            if args[0] is None:
                self._no_rig = True
                self._physics_outputs = frozenset()
            else:
                rig = checked_rig(json.loads(args[0]), self._order)
                self.model.load_physics(json.dumps(rig, ensure_ascii=False).encode())
                self._physics_outputs = frozenset(row["Destination"]["Id"] for group in rig["PhysicsSettings"]
                                                  for row in group["Output"])
                self._no_rig = False
        elif name == "expression_library":
            self._library(*args)
        elif name == "drawables":
            self._opacity_factors = {self._drawables[i]: max(0.0, min(1.0, float(v))) for i, v in args[0].items()
                                     if i in self._drawables}
        elif name == "model_opacity":
            self._edit_opacity = max(0., min(1., float(args[0])))
        elif name == "pose":
            self._posed = True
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

    def _window_duration(self):
        return self._duration() or float("inf")

    def _pass_events(self, end, *, hold=False):
        previous, self.elapsed = self.elapsed, end
        if self.playing:
            self._timed_events(False)
        if hold:
            self.elapsed = previous

    def _window_start(self, start):
        self.command("seek", start)
        # A scrub omits the key under the pointer. A new loop plays it.
        self._pending = [row for row in self._timing[self.motion[:2]][1] if row[0] >= start]

    def draw(self, delta):
        state = self.draw_window(delta, self.elapsed, reacting=bool(self.return_to))
        if self._active_camera:
            state["camera_view"] = self._active_camera
        if self._posed and (self.physics or self.auto_blink or self.auto_breath or self.expression):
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
