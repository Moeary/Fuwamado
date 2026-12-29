"""Project actual companion window coordinates onto a small, privacy-preserving desktop map."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Box:
    x: int
    y: int
    width: int
    height: int

    @classmethod
    def edges(cls, left, top, right, bottom):
        return cls(left, top, right - left, bottom - top)

    @property
    def right(self):
        return self.x + self.width

    @property
    def bottom(self):
        return self.y + self.height

    @property
    def center(self):
        return self.x + self.width / 2, self.y + self.height / 2

    def distance(self, x, y):
        """Squared distance to the closest point, including the interior."""
        return max(self.x - x, 0, x - self.right) ** 2 + max(self.y - y, 0, y - self.bottom) ** 2

    def reachable(self, screens):
        """Retain deliberate partial placement, unless all grab areas disappeared with a monitor."""
        return not screens or any(min(self.right, area.right) - max(self.x, area.x) >= min(self.width, 48)
                                  and min(self.bottom, area.bottom) - max(self.y, area.y) >= min(self.height, 48)
                                  for area in screens)

    def fit(self, width, height, x, y):
        # Keep the whole model reachable, centering an oversized one on that axis.
        def clamp(value, start, room):
            return round(start + room / 2 if room < 0 else max(start, min(value, start + room)))

        return Box(clamp(x, self.x, self.width - width), clamp(y, self.y, self.height - height), width, height)


def workspace(frames, areas):
    """Some window managers expose positions only. Keep those windows in a labeled relative map."""
    screens = []
    for area in sorted((a for a in areas if a and a.width > 0 and a.height > 0), key=lambda a: a.width * a.height):
        # One backend reports the usable area, another the whole monitor including the menu bar.
        if not any(s.distance(*area.center) == 0 and area.distance(*s.center) == 0 for s in screens):
            screens.append(area)
    if screens:
        return tuple(screens), True
    if not frames:
        return (Box(0, 0, 1, 1),), False
    return (Box.edges(min(0, *(f.x for f in frames)), min(0, *(f.y for f in frames)),
                      max(1, *(f.right for f in frames)), max(1, *(f.bottom for f in frames))),), False


@dataclass(frozen=True, slots=True)
class Map:
    screens: tuple[Box, ...]
    scale: float
    left: float
    top: float

    @classmethod
    def within(cls, screens, width, height):
        x, y = min(s.x for s in screens), min(s.y for s in screens)
        w, h = max(s.right for s in screens) - x, max(s.bottom for s in screens) - y
        factor = min(max(1, width) / w, max(1, height) / h)
        return cls(screens, factor, (width - w * factor) / 2 - x * factor, (height - h * factor) / 2 - y * factor)

    def rect(self, box):
        return dict(left=self.left + box.x * self.scale, top=self.top + box.y * self.scale,
                    width=box.width * self.scale, height=box.height * self.scale)

    def at(self, x, y):
        return (x - self.left) / self.scale, (y - self.top) / self.scale

    def place(self, box, x, y, offset=None):
        """Preserve the grabbed point. A tap on empty space centers the selection there."""
        dx, dy = offset or (box.width / 2, box.height / 2)
        screen = min(self.screens, key=lambda s: s.distance(x, y))
        return screen.fit(box.width, box.height, x - dx, y - dy)
