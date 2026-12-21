"""The keyframe curves of one track, with a ruler and the playhead.

A plain control the editor store keeps, not a component: the playhead moves
with every frame, and drags redraw it, without rendering the page again.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import flet as ft
import flet.canvas as cv

from ...presentation import curves
from ..theme import palette_for
from .kept import Kept, refresh

RULER = 22  # logical pixels
MARGIN = 14  # left and right, so the first and last key can be grabbed
KEY, HANDLE = 5, 4  # radii
GRAB = 9  # distance that counts as a hit
TICKS = (0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60)


@dataclass(frozen=True)
class Track:
    key: object
    label: str
    channels: tuple[str, ...] = ("value",)
    limits: tuple[float, float] | None = None  # values allowed; the view spans them


class _Layer(Kept, cv.Canvas):
    pass


class CurveEditor(Kept, ft.GestureDetector):
    """``on_seek(time)``, ``on_select(index or None)`` and ``on_change(frames, index)`` report what the user did."""

    def __init__(self, page: ft.Page, *, on_seek: Callable[[float], None], on_select: Callable[[int | None], None],
                 on_change: Callable[[list[dict], int | None], None]):
        self._host = page
        self._on_seek, self._on_select, self._on_change = on_seek, on_select, on_change
        self._track: Track | None = None
        self._frames: list[dict] = []
        self._duration = 1.0
        self._range: tuple[float, float] | None = None
        self._time = 0.0
        self._selected: int | None = None
        self._size = (0.0, 0.0)
        self._view = (-1.0, 1.0)  # lowest and highest value shown
        self._drag: tuple | None = None
        self._changed = False
        self._curves = _Layer(left=0, top=0, right=0, bottom=0)
        self._head = _Layer(left=0, top=0, right=0, bottom=0)
        super().__init__(
            expand=True, drag_interval=16, on_size_change=self._resized, on_pan_down=self._down, on_pan_update=self._move,
            on_pan_end=self._up, on_double_tap_down=self._add,
            content=ft.Stack(expand=True, controls=[self._curves, self._head]))

    # ── what it shows ────────────────────────────────────────────────────────

    def show(self, track: Track | None, frames: list[dict], duration: float, *, selected: int | None = None,
             play_range: tuple[float, float] | None = None) -> None:
        if self._drag is None:
            self._track, self._frames, self._duration = track, frames, max(duration, 1e-3)
            self._selected = selected if selected is not None and selected < len(frames) else None
            self._range = play_range
            self._view = curves.bounds(frames, track.channels, track.limits) if track else (-1.0, 1.0)
            self.redraw()

    def set_time(self, time: float) -> None:
        self._time = time
        self._draw_head()

    def redraw(self) -> None:
        self._draw_curves()
        self._draw_head()

    # ── positions ────────────────────────────────────────────────────────────

    def _x(self, time: float) -> float:
        return MARGIN + time / self._duration * max(1.0, self._size[0] - 2 * MARGIN)

    def _y(self, value: float) -> float:
        low, high = self._view
        return RULER + (high - value) / (high - low) * max(1.0, self._size[1] - RULER)

    def _time_at(self, x: float) -> float:
        part = (x - MARGIN) / max(1.0, self._size[0] - 2 * MARGIN)
        return max(0.0, min(1.0, part)) * self._duration

    def _value_at(self, y: float) -> float:
        low, high = self._view
        return high - (y - RULER) / max(1.0, self._size[1] - RULER) * (high - low)

    # ── drawing ──────────────────────────────────────────────────────────────

    def _draw_head(self) -> None:
        color = palette_for(self._host).danger.fg
        x = self._x(min(self._time, self._duration))
        self._head.shapes = [
            cv.Line(x, 0, x, self._size[1], paint=ft.Paint(color=color, stroke_width=1.5)),
            cv.Path([cv.Path.MoveTo(x - 5, 0), cv.Path.LineTo(x + 5, 0), cv.Path.LineTo(x, 8), cv.Path.Close()],
                    paint=ft.Paint(color=color))]
        refresh(self._head)

    def _draw_curves(self) -> None:
        width, height = self._size
        if width < 40 or height < RULER + 20:
            return
        palette = palette_for(self._host)
        grid = ft.Paint(color=palette.outline_variant, stroke_width=1)
        text = ft.TextStyle(size=10, color=palette.on_surface_variant)
        shapes: list[cv.Shape] = [cv.Line(0, RULER, width, RULER, paint=grid)]
        step = next((t for t in TICKS if t * (width - 2 * MARGIN) / self._duration >= 60), TICKS[-1])
        for n in range(int(self._duration / step + 1e-6) + 1):
            x = self._x(n * step)
            shapes += [cv.Line(x, RULER - 5, x, height, paint=grid),
                       cv.Text(x + 3, 3, f"{n * step:g}", style=text)]
        low, high = self._view
        for value in _marks(low, high, max(2, int((height - RULER) / 45))):
            y = self._y(value)
            shapes += [cv.Line(0, y, width, y, paint=grid), cv.Text(2, y - 13, f"{value:g}", style=text)]
        if self._range is not None:
            shade = ft.Paint(color=ft.Colors.with_opacity(0.12, palette.on_surface))
            start, end = map(self._x, self._range)
            shapes += [cv.Rect(0, RULER, max(0.0, start), height - RULER, paint=shade),
                       cv.Rect(end, RULER, max(0.0, width - end), height - RULER, paint=shade)]
        if self._track is not None and self._frames:
            colors = (palette.primary, palette.warning.fg)
            for channel, color in zip(self._track.channels, colors, strict=False):
                shapes.append(self._path(channel, color))
                shapes += self._handle_shapes(channel, color)
                for index, frame in enumerate(self._frames):
                    on = index == self._selected
                    x, y, r = self._x(frame["time"]), self._y(frame[channel]), KEY + (2 if on else 0)
                    diamond = [cv.Path.MoveTo(x, y - r), cv.Path.LineTo(x + r, y), cv.Path.LineTo(x, y + r),
                               cv.Path.LineTo(x - r, y), cv.Path.Close()]
                    shapes += [cv.Path(diamond, paint=ft.Paint(color=color if on else palette.card)),
                               cv.Path(diamond, paint=ft.Paint(color=color, stroke_width=1.6,
                                                               style=ft.PaintingStyle.STROKE))]
        self._curves.shapes = shapes
        refresh(self._curves)

    def _path(self, channel: str, color: str) -> cv.Path:
        first = self._frames[0]
        parts: list = [cv.Path.MoveTo(0, self._y(first[channel])), cv.Path.LineTo(self._x(first["time"]), self._y(first[channel]))]
        for frame, following in zip(self._frames, self._frames[1:], strict=False):
            kind = frame.get("interpolation", curves.LINEAR)
            x, y = self._x(following["time"]), self._y(following[channel])
            if kind == curves.BEZIER:
                (t1, v1), (t2, v2) = curves.handles(frame, following, channel)
                parts.append(cv.Path.CubicTo(self._x(t1), self._y(v1), self._x(t2), self._y(v2), x, y))
                continue
            if kind == curves.STEPPED:
                parts.append(cv.Path.LineTo(x, self._y(frame[channel])))
            elif kind == curves.INVERSE_STEPPED:
                parts.append(cv.Path.LineTo(self._x(frame["time"]), y))
            parts.append(cv.Path.LineTo(x, y))
        parts.append(cv.Path.LineTo(self._size[0], self._y(self._frames[-1][channel])))
        return cv.Path(parts, paint=ft.Paint(color=color, stroke_width=2, style=ft.PaintingStyle.STROKE))

    def _shown_handles(self, channel: str) -> list[tuple[int, int, tuple[float, float], tuple[float, float]]]:
        """(segment, which, key, handle) around the selected key, in pixels."""
        found = []
        for index in (self._selected - 1, self._selected) if self._selected is not None else ():
            if 0 <= index < len(self._frames) - 1 and self._frames[index].get("interpolation") == curves.BEZIER:
                frame, following = self._frames[index], self._frames[index + 1]
                for which, (key, point) in enumerate(zip((frame, following), curves.handles(frame, following, channel),
                                                         strict=True)):
                    found.append((index, which, (self._x(key["time"]), self._y(key[channel])),
                                  (self._x(point[0]), self._y(point[1]))))
        return found

    def _handle_shapes(self, channel: str, color: str) -> list[cv.Shape]:
        shapes: list[cv.Shape] = []
        for _index, _which, key, point in self._shown_handles(channel):
            shapes += [cv.Line(*key, *point, paint=ft.Paint(color=color, stroke_width=1)),
                       cv.Circle(*point, HANDLE, paint=ft.Paint(color=color))]
        return shapes

    # ── the pointer ──────────────────────────────────────────────────────────

    def _resized(self, event) -> None:
        self._size = (event.width, event.height)
        self.redraw()

    def _hit(self, x: float, y: float) -> tuple | None:
        if self._track is None or y < RULER:
            return None
        for channel in self._track.channels:
            for index, which, _key, point in self._shown_handles(channel):
                if math.dist(point, (x, y)) <= GRAB:
                    return "handle", index, channel, which
        near = [(math.dist((self._x(f["time"]), self._y(f[c])), (x, y)), i, c)
                for i, f in enumerate(self._frames) for c in self._track.channels]
        distance, index, channel = min(near, default=(math.inf, 0, ""))
        return ("key", index, channel) if distance <= GRAB else None

    def _down(self, event) -> None:
        x, y = event.local_position.x, event.local_position.y
        self._drag = self._hit(x, y) or ("seek",)
        self._changed = False
        if self._drag[0] == "key":
            self._selected = self._drag[1]
            self._draw_curves()
            self._on_select(self._selected)
        elif self._drag[0] == "seek":
            if y >= RULER and self._selected is not None:
                self._selected = None
                self._draw_curves()
                self._on_select(None)
            self._on_seek(self._time_at(x))

    def _move(self, event) -> None:
        if self._drag is None:
            return
        x, y = event.local_position.x, event.local_position.y
        if self._drag[0] == "seek":
            self._on_seek(self._time_at(x))
            return
        if self._drag[0] == "key":
            _kind, index, channel = self._drag
            self._frames = curves.move(self._frames, index, time=self._time_at(x), values={channel: self._value_at(y)},
                                       duration=self._duration, limits=self._track.limits)
        else:
            _kind, index, channel, which = self._drag
            self._frames = curves.move_handle(self._frames, index, channel, which, self._time_at(x), self._value_at(y))
        self._changed = True
        self._draw_curves()

    def _up(self, _event) -> None:
        self._drag = None
        if self._changed:
            self._changed = False
            self._on_change(self._frames, self._selected)

    def _add(self, event) -> None:
        """A double click on the empty curve makes a key there."""
        x, y = event.local_position.x, event.local_position.y
        if self._track is None or y < RULER or self._hit(x, y) is not None:
            return
        time = self._time_at(x)
        values = {c: curves.value_at(self._frames, c, time) for c in self._track.channels}
        value = self._value_at(y)
        if len(values) == 1 or not self._frames:
            low, high = self._track.limits or (-math.inf, math.inf)
            values = dict.fromkeys(self._track.channels, max(low, min(high, value)))
        frames, index = curves.put(self._frames, time, values)
        self._on_change(frames, index)


def _marks(low: float, high: float, count: int) -> list[float]:
    raw = (high - low) / count
    size = 10 ** math.floor(math.log10(raw))
    step = next(size * n for n in (1, 2, 5, 10) if size * n >= raw)
    first = math.ceil(low / step)
    return [round(n * step, 10) for n in range(first, int(high // step) + 1)]
