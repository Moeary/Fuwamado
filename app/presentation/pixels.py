"""Exact source pixels for the export loupe. Coordinates use the image's top-left origin."""
from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True, slots=True)
class Lens:
    x: float
    y: float
    zoom: int = 4
    plane: str = "color"

    def at(self, size, x, y):
        return replace(self, x=min(size[0] - 1, max(0., x)), y=min(size[1] - 1, max(0., y)))

    def drag(self, size, dx, dy):
        # Keep fractional motion, otherwise many small drags at high magnification would be lost.
        return self.at(size, self.x - dx / self.zoom, self.y - dy / self.zoom)

    def magnify(self, steps):
        return replace(self, zoom=int(max(1, min(32, self.zoom * 2 ** steps))))

    @property
    def pixel(self):
        return round(self.x), round(self.y)

    @classmethod
    def from_view(cls, image, viewport, transform=None):
        w, h = image
        px, py = viewport
        fit = min(px / w, py / h)
        x, y = px / 2, py / 2
        scale = 1.
        if transform is not None:
            x = (x - transform.translation_x) / transform.scale
            y = (y - transform.translation_y) / transform.scale
            scale = transform.scale
        zoom = 4
        while zoom < min(32, fit * scale):
            zoom *= 2
        return cls(0., 0., zoom).at(image, w // 2 + (x - px / 2) / fit, h // 2 + (y - py / 2) / fit)

    def tile(self, size, viewport):
        """Clamp the crop, keeping the actual pointer on the requested pixel even at the four edges."""
        def axis(span, space, i):
            count = max(1, min(span, int(space / self.zoom)))
            start = min(span - count, max(0, i - count // 2))
            return start, start + count

        x, y = self.pixel
        left, right = axis(size[0], viewport[0], x)
        top, bottom = axis(size[1], viewport[1], y)
        return Tile(left, top, right, bottom, self.zoom)


@dataclass(frozen=True, slots=True)
class Tile:
    left: int
    top: int
    right: int
    bottom: int
    zoom: int

    @property
    def box(self):
        return self.left, self.top, self.right, self.bottom

    @property
    def size(self):
        return (self.right - self.left) * self.zoom, (self.bottom - self.top) * self.zoom

    def locate(self, x, y):
        return (self.left + max(0, min(self.right - self.left - 1, int(x / self.zoom))),
                self.top + max(0, min(self.bottom - self.top - 1, int(y / self.zoom))))

    def pointer(self, x, y):
        return (x - self.left + .5) * self.zoom, (y - self.top + .5) * self.zoom
