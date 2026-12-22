"""A texture page beside the model: outlines of what is selected and what lies under a click.

Positions are parts of the page, 0…1 from its top left.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

Point = tuple[float, float]
Line = tuple[Point, ...]  # closed


@dataclass(frozen=True)
class Sheet:
    pages: tuple[str, ...]
    page: int
    width: int
    height: int
    chosen: tuple[Line, ...] = ()
    sharing: tuple[Line, ...] = ()  # others that use the same pixels


def loops(corners: Sequence[int]) -> list[list[int]]:
    """The outline of a triangle mesh and of its holes, as closed rows of vertices."""
    edges = Counter(tuple(sorted(e)) for i in range(0, len(corners) - 2, 3)
                    for a, b, c in [corners[i:i + 3]] for e in ((a, b), (b, c), (c, a)))
    following: dict[int, set[int]] = defaultdict(set)
    for (a, b), count in edges.items():
        if count == 1 and a != b:  # an edge inside belongs to two triangles
            following[a].add(b)
            following[b].add(a)
    found = []
    while following:
        start = at = next(iter(following))
        row = []
        while following.get(at):
            row.append(at)
            onward = following[at].pop()
            following[onward].discard(at)
            for vertex in (at, onward):
                if not following[vertex]:
                    del following[vertex]
            at = onward
            if at == start:
                break
        found.append(row)
    return found


def mesh_lines(drawable: dict) -> list[Line]:
    points = drawable["uvs"]
    return [tuple((points[i][0], 1 - points[i][1]) for i in row) for row in loops(drawable["indices"])]


def _inside(x: float, y: float, a: Point, b: Point, c: Point) -> bool:
    sides = [(q[0] - p[0]) * (y - p[1]) - (q[1] - p[1]) * (x - p[0]) for p, q in ((a, b), (b, c), (c, a))]
    return all(s >= 0 for s in sides) or all(s <= 0 for s in sides)


def meshes_at(x: float, y: float, drawables: Iterable[dict]) -> list[str]:
    """The ArtMeshes that use this point of the page, the smallest first."""
    found = []
    for drawable in drawables:
        points = [(u, 1 - v) for u, v in drawable["uvs"]]
        if not points:
            continue
        left, right = min(p[0] for p in points), max(p[0] for p in points)
        top, bottom = min(p[1] for p in points), max(p[1] for p in points)
        if not (left <= x <= right and top <= y <= bottom):
            continue
        corners = drawable["indices"]
        if any(_inside(x, y, *(points[i] for i in corners[at:at + 3])) for at in range(0, len(corners) - 2, 3)):
            found.append(((right - left) * (bottom - top), drawable["id"]))
    return [identifier for _area, identifier in sorted(found)]


def rectangle(x: float, y: float, width: float, height: float) -> Line:
    return (x, y), (x + width, y), (x + width, y + height), (x, y + height)


class Cycle:
    """Clicking the same spot again takes the next of the things that lie there."""

    def __init__(self, near: float):
        self._near = near
        self._last: tuple[Point, int] = ((-1e9, -1e9), 0)

    def pick(self, at: Point, found: Sequence):
        (x, y), depth = self._last
        depth = (depth + 1) % len(found) if abs(x - at[0]) + abs(y - at[1]) < self._near else 0
        self._last = at, depth
        return found[depth]
