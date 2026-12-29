"""Zoom and pan of the previewed model, in flet-anim's view units.

A point ``v`` of the picture is drawn at ``zoom * v + (x, y)``; the visible
frame spans -1…1 on both axes, x to the right and y up.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

ZOOM_MIN, ZOOM_MAX = 0.1, 20.0
OFFSET_MAX = 20.0
MISFIT = 1.12
STEP = 1.2  # one press of the zoom buttons


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True, slots=True)
class Viewport:
    zoom: float = 1.0
    x: float = 0.0
    y: float = 0.0

    def moved(self, dx: float, dy: float) -> Viewport:
        return replace(self, x=_clamp(self.x + dx, -OFFSET_MAX, OFFSET_MAX),
                       y=_clamp(self.y + dy, -OFFSET_MAX, OFFSET_MAX))

    def frame(self, points, *, fill=.78):
        """Center projected picture points without compounding the previous framing."""
        visible = [(x, y) for x, y in points if math.isfinite(x) and math.isfinite(y)]
        if not visible:
            return None
        x, y = zip(*visible, strict=True)
        cx, cy = (min(x) + max(x)) / 2, (min(y) + max(y)) / 2
        span = max(max(x) - min(x), max(y) - min(y)) / self.zoom
        # One point still needs a little context. Keep off-canvas targets
        # centered even when the renderer cannot pan beyond its hard limit.
        dx, dy = (self.x - cx) / self.zoom, (self.y - cy) / self.zoom
        zoom = max(ZOOM_MIN, min(ZOOM_MAX, 2 * fill / max(.14, span), OFFSET_MAX / max(1., abs(dx), abs(dy))))
        return Viewport(zoom).moved(dx * zoom, dy * zoom)

    def zoomed(self, factor: float, at: tuple[float, float] = (0.0, 0.0)) -> Viewport:
        """Zoom while the point under ``at`` stays where it is."""
        zoom = _clamp(self.zoom * factor, ZOOM_MIN, ZOOM_MAX)
        ratio = zoom / self.zoom
        return Viewport(zoom, _clamp(at[0] - (at[0] - self.x) * ratio, -OFFSET_MAX, OFFSET_MAX),
                        _clamp(at[1] - (at[1] - self.y) * ratio, -OFFSET_MAX, OFFSET_MAX))


@dataclass(frozen=True, slots=True)
class Stage:
    """Where a picture of ``picture`` pixels lies inside the stage control (fitted, centered)."""

    width: float
    height: float
    picture: tuple[int, int]

    @property
    def shown(self) -> tuple[float, float]:
        w, h = self.picture
        scale = min(self.width / w, self.height / h)
        return w * scale, h * scale

    @property
    def stretch(self) -> float:
        """How much to enlarge the picture to reach the stage's edge; a smaller stage shrinks it by itself."""
        w, h = self.picture
        return max(1.0, min(self.width / w, self.height / h))

    @property
    def misfit(self) -> bool:
        """The picture is clearly smaller than the stage, or of another shape: one made anew would look better."""
        w, h = self.picture
        across, down = self.width / w, self.height / h
        return min(across, down) > MISFIT or max(across, down) / min(across, down) > MISFIT

    def reference(self, size, view: Viewport, captured: Viewport, *, reflected=False) -> tuple[float, float, float, float]:
        """Move a captured stage with its model. Use the same fit for both letterbox axes."""
        w, h = self.shown
        sw, sh = size
        fit = min(w / sw, h / sh)
        ratio = view.zoom / captured.zoom
        width, height = sw * fit * ratio, sh * fit * ratio
        old_x = (-1 if reflected else 1) * captured.x
        left = (self.width - width + view.x * w - old_x * width) / 2
        top = (self.height - height - view.y * h + captured.y * height) / 2
        return left, top, width, height

    def delta(self, dx: float, dy: float) -> tuple[float, float]:
        """A pointer move in logical pixels, in view units."""
        w, h = self.shown
        return 2 * dx / w, -2 * dy / h

    def point(self, px: float, py: float) -> tuple[float, float]:
        """A pointer position in the stage, in view units."""
        return self.delta(px - self.width / 2, py - self.height / 2)

    def fraction(self, px: float, py: float) -> tuple[float, float]:
        """The same position as 0…1 of the picture from its top left, clamped (Live2D's gaze)."""
        x, y = self.point(px, py)
        return _clamp((x + 1) / 2, 0.0, 1.0), _clamp((1 - y) / 2, 0.0, 1.0)
