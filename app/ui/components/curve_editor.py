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


@dataclass(frozen=True)
class Track:
    key: object
    label: str
    channels: tuple[str, ...] = ("value",)
    limits: tuple[float, float] | None = None  # values allowed; the view spans them
    defaults: tuple[float, ...] = ()  # setup values for an empty multi-channel track


class _Layer(Kept, cv.Canvas):
    pass


class CurveEditor(Kept, ft.GestureDetector):
    """``on_seek(time)``, ``on_select(index or None)`` and ``on_change(frames, index)`` report what the user did."""

    def __init__(self, page: ft.Page, *, on_seek: Callable[[float], None], on_select: Callable[[int | None], None],
                 on_change: Callable[[list[dict], int | None], None], on_preview: Callable[[dict | None], None] | None = None):
        self._host = page
        self._on_seek, self._on_select, self._on_change = on_seek, on_select, on_change
        self._on_preview = on_preview
        self._before: list[dict] | None = None
        self._track: Track | None = None
        self._frames: list[dict] = []
        self._duration = 1.0
        self._range: tuple[float, float] | None = None
        self._time = 0.0
        self._window: tuple[float, float] | None = None
        self._fps, self._snap, self._numbers = 30.0, False, False
        self._context = None
        self._markers: tuple[float, ...] = ()
        self._shots: tuple[float, ...] = ()
        self._deforms: tuple[float, ...] | None = None
        self.solo: str = ""
        self._selected: int | None = None
        self._size = (0.0, 0.0)
        self._view = (-1.0, 1.0)  # lowest and highest value shown
        self._drag: tuple | None = None
        self._changed = False
        self._curves = _Layer(left=0, top=0, right=0, bottom=0)
        self._head = _Layer(left=0, top=0, right=0, bottom=0)
        super().__init__(
            expand=True, drag_interval=16, on_size_change=self._resized, on_scroll=self._scroll,
            on_pan_down=self._down, on_pan_update=self._move,
            on_pan_end=self._up, on_pan_cancel=self._cancel, on_double_tap_down=self._add,
            content=ft.Stack(expand=True, controls=[self._curves, self._head]))

    # ── what it shows ────────────────────────────────────────────────────────

    def show(self, track: Track | None, frames: list[dict], duration: float, *, selected: int | None = None,
             play_range: tuple[float, float] | None = None, fps: float = 30.0, snap: bool = False,
             numbers: bool = False, context=None, markers: tuple[float, ...] = (), shots: tuple[float, ...] = (),
             deforms: tuple[float, ...] | None = None) -> None:
        if self._drag is not None and (self._track != track or self._context != context):
            self._cancel(None)
        if self._drag is None:
            if self._duration != duration or self._context != context:
                self._window = None
            self._context = context
            self._markers, self._shots, self._deforms = markers, shots, deforms
            self._fps, self._snap, self._numbers = fps, snap, numbers
            if not track or not self._track or track.key != self._track.key:
                self.solo = ""
            self._track, self._frames, self._duration = track, frames, max(duration, 1e-3)
            self._selected = selected if selected is not None and selected < len(frames) else None
            self._range = play_range
            self.isolate(self.solo)

    @property
    def channels(self):
        if not self._track:
            return ()
        return (self.solo,) if self.solo else self._track.channels

    def isolate(self, channel: str) -> None:
        track = self._track
        self.solo = channel if track and channel in track.channels else ""
        self._view = curves.bounds(self._frames, self.channels, track.limits) if track else (-1., 1.)
        self.redraw()

    def set_time(self, time: float) -> None:
        self._time = time
        if self._window and self._drag is None and not self._window[0] <= time <= self._window[1]:
            self._focus(time, self._window[1] - self._window[0])
        self._draw_head()

    def redraw(self) -> None:
        self._draw_curves()
        self._draw_head()

    # ── positions ────────────────────────────────────────────────────────────

    @property
    def visible_time(self) -> tuple[float, float]:
        return self._window or (0.0, self._duration)

    def _focus(self, time: float, length: float, pivot: float = 0.5) -> None:
        length = min(self._duration, max(2 / self._fps, length))
        start = min(max(0.0, time - length * pivot), self._duration - length)
        self._window = (start, start + length) if length < self._duration else None
        self._draw_curves()

    def zoom_time(self, factor: float | None, at: float | None = None) -> None:
        """Zoom around the pointer or the playhead. A zero factor fits the marked range."""
        if self._drag is not None:
            return
        start, end = self.visible_time
        if factor:
            pivot = 0.5 if at is None else min(1.0, max(0.0, (at - start) / (end - start)))
            self._focus(self._time if at is None else at, (end - start) / factor, pivot)
        elif factor == 0 and self._range:
            self._focus(sum(self._range) / 2, self._range[1] - self._range[0])
        else:
            self._window = None
            self._draw_curves()
        self._draw_head()

    def _scroll(self, event) -> None:
        if self._drag is not None:
            return
        dx, dy = event.scroll_delta.x, event.scroll_delta.y
        if abs(dx) > abs(dy):
            start, end = self.visible_time
            length = end - start
            self._focus((start + end) / 2 + dx * length / max(1, self._size[0]), length)
            self._draw_head()
        elif dy:
            self.zoom_time(1.2 ** max(-3, min(3, -dy / 40)), self._time_at(event.local_position.x, snap=False))

    def _x(self, time: float) -> float:
        start, end = self.visible_time
        return MARGIN + (time - start) / (end - start) * max(1.0, self._size[0] - 2 * MARGIN)

    def _y(self, value: float) -> float:
        low, high = self._view
        return RULER + (high - value) / (high - low) * max(1.0, self._size[1] - RULER)

    def _time_at(self, x: float, *, snap: bool = True) -> float:
        start, end = self.visible_time
        part = (x - MARGIN) / max(1.0, self._size[0] - 2 * MARGIN)
        time = start + max(0.0, min(1.0, part)) * (end - start)
        if snap and self._snap and 0 < time < self._duration:
            time = min(self._duration, round(time * self._fps) / self._fps)
        return time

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
        left, right = self.visible_time
        count = max(2, int((width - 2 * MARGIN) / 68))
        if self._numbers:
            step = max(1, math.ceil((right - left) * self._fps / count))
            ticks = [(n / self._fps, f"{n}f") for n in range(math.ceil(left * self._fps / step) * step,
                                                             math.floor(right * self._fps + 1e-6) + 1, step)]
        else:
            ticks = [(t, f"{t:g}") for t in _marks(left, right, count)]
        if self._snap and (width - 2 * MARGIN) / ((right - left) * self._fps) >= 7:
            for n in range(math.ceil(left * self._fps), math.floor(right * self._fps) + 1):
                x = self._x(n / self._fps)
                shapes.append(cv.Line(x, RULER - 4, x, RULER, paint=grid))
        for t, label in ticks:
            x = self._x(t)
            shapes += [cv.Line(x, RULER - 5, x, height, paint=grid), cv.Text(x + 3, 3, label, style=text)]
        low, high = self._view
        if self._deforms is not None:
            y = (height + RULER) / 2
            shapes.append(cv.Line(0, y, width, y, paint=grid))
            for x in sorted({round(self._x(t)) for t in self._deforms if left <= t <= right}):
                shapes.append(cv.Path([cv.Path.MoveTo(x, y - 6), cv.Path.LineTo(x + 6, y), cv.Path.LineTo(x, y + 6),
                                       cv.Path.LineTo(x - 6, y), cv.Path.Close()], paint=ft.Paint(color=palette.primary)))
        for value in (() if self._deforms is not None else _marks(low, high, max(2, int((height - RULER) / 45)))):
            y = self._y(value)
            shapes += [cv.Line(0, y, width, y, paint=grid), cv.Text(2, y - 13, f"{value:g}", style=text)]
        if self._range is not None:
            shade = ft.Paint(color=ft.Colors.with_opacity(0.12, palette.on_surface))
            start, end = map(self._x, self._range)
            shapes += [cv.Rect(0, RULER, max(0.0, start), height - RULER, paint=shade),
                       cv.Rect(end, RULER, max(0.0, width - end), height - RULER, paint=shade)]
        for x in sorted({round(self._x(t)) for t in self._shots if left <= t <= right}):
            shapes.append(cv.Rect(x - 4, RULER - 1, 8, 4, paint=ft.Paint(color=palette.info.fg)))
        for x in sorted({round(self._x(t)) for t in self._markers if left <= t <= right}):
            shapes += [cv.Line(x, RULER, x, height, paint=ft.Paint(color=ft.Colors.with_opacity(.5, palette.warning.fg))),
                       cv.Path([cv.Path.MoveTo(x - 5, RULER - 6), cv.Path.LineTo(x + 5, RULER - 6),
                                cv.Path.LineTo(x, RULER + 2), cv.Path.Close()], paint=ft.Paint(color=palette.warning.fg))]
        if self._track is not None and self._frames:
            colors = (palette.primary, palette.warning.fg, palette.success.fg, palette.danger.fg, palette.on_surface, palette.info.fg)
            for channel in self.channels:
                color = colors[self._track.channels.index(channel) % len(colors)]
                shapes.append(self._path(channel, color))
                shapes += self._handle_shapes(channel, color)
                for index, frame in enumerate(self._frames):
                    if not left <= frame["time"] <= right:
                        continue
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
        for channel in self.channels:
            for index, which, _key, point in self._shown_handles(channel):
                if math.dist(point, (x, y)) <= GRAB:
                    return "handle", index, channel, which
        near = [(math.dist((self._x(f["time"]), self._y(f[c])), (x, y)), i, c)
                for i, f in enumerate(self._frames) for c in self.channels]
        distance, index, channel = min(near, default=(math.inf, 0, ""))
        return ("key", index, channel) if distance <= GRAB else None

    def _down(self, event) -> None:
        x, y = event.local_position.x, event.local_position.y
        self._drag = self._hit(x, y) or ("seek",)
        self._before = self._frames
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
            snaps = (*self._markers, *self._shots) if y <= RULER else self._deforms
            if snaps:
                nearest = min(snaps, key=lambda t: abs(self._x(t) - x))
                if abs(self._x(nearest) - x) <= GRAB:
                    self._on_seek(nearest)
                    return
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
            if self._on_preview is not None:
                self._on_preview(self._frames[index])
        else:
            _kind, index, channel, which = self._drag
            self._frames = curves.move_handle(self._frames, index, channel, which, self._time_at(x, snap=False), self._value_at(y))
        self._changed = True
        self._draw_curves()

    def _cancel(self, _event) -> None:
        """A lost pointer must not leave the curve locked to an unfinished gesture."""
        before, self._before, self._drag = self._before, None, None
        if self._changed and before is not None:
            self._frames, self._changed = before, False
            self._draw_curves()
            if self._on_preview is not None:
                self._on_preview(None)

    def _up(self, _event) -> None:
        self._drag = self._before = None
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
        if not self._frames and self._track.defaults:
            values.update(zip(self._track.channels, self._track.defaults, strict=True))
        if len(self.channels) == 1 or not self._frames:
            low, high = self._track.limits or (-math.inf, math.inf)
            channels = self.channels[:1] if self._track.defaults else self.channels
            values.update(dict.fromkeys(channels, max(low, min(high, value))))
        self._cancel(None)
        frames, index = curves.put(self._frames, time, values)
        self._on_change(frames, index)


def _marks(low: float, high: float, count: int) -> list[float]:
    raw = (high - low) / count
    size = 10 ** math.floor(math.log10(raw))
    step = next(size * n for n in (1, 2, 5, 10) if size * n >= raw)
    first = math.ceil(low / step)
    return [round(n * step, 10) for n in range(first, int(high // step) + 1)]
