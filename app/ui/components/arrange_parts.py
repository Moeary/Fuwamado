"""Panes, transport and time ruler shared by the two arrangement editors."""
from __future__ import annotations

import math

import flet as ft
import flet.canvas as cv

from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space

EDGE = 7.  # keeps the playhead and the first key inside a lane
LABEL_SPACE = 64  # between two labelled seconds


def pane(shell, content, *, framed=True, well=False, **kwargs):
    """A bordered area of the studio layout; without a frame only its place in the tree is kept."""
    if framed:
        palette = palette_for(shell.page)
        kwargs = {"bgcolor": palette.container if well else palette.card, "border_radius": Radius.CARD,
                  "border": ft.Border.all(1, palette.outline_variant), **kwargs}
    return ft.Container(content=content, **kwargs)


def empty():
    """Holds a place, so that fields after it are not mounted again when the layout changes."""
    return ft.Container(visible=False)


def heading(shell, icon, title):
    """The title of a group of fields. It stays in the tree, unseen, where space is short."""
    palette = palette_for(shell.page)
    return ft.Row(visible=not shell.state.layout.small_inspector, spacing=Space.XS, controls=[
        ft.Icon(icon, size=Size.ICON_SM, color=palette.primary),
        ft.Text(title, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                style=text_style(TYPE.label, color=palette.on_surface_variant))])


def play_style(shell):
    palette = palette_for(shell.page)
    return ft.ButtonStyle(bgcolor=palette.primary_container, icon_color=palette.on_primary_container)


def transport(play, slider, clock, actions=None):
    """Playback in one row. In the studio layout the main actions follow it."""
    if actions is None:
        return ft.Row(spacing=0, controls=[play, slider, ft.Text(clock, style=text_style(TYPE.meta))])
    return ft.Container(height=Size.TOUCH_TARGET, content=ft.Row(spacing=Space.SM, controls=[
        play, ft.Text(clock, style=text_style(TYPE.card_title)), slider, *actions]))


def position(total, width):
    """Seconds to horizontal pixels of a lane."""
    return lambda at: EDGE + (width - 2 * EDGE) * at / total


def seconds(x, total, width):
    return min(1., max(0., (x - EDGE) / (width - 2 * EDGE))) * total


def interval(total, width):
    """1, 2 or 5 times a power of ten, with room for a label."""
    least = total * LABEL_SPACE / max(1., width - 2 * EDGE)
    power = 10. ** math.floor(math.log10(least))
    return next((n * power for n in (1, 2, 5) if n * power >= least), 10 * power)


def _stamp(at, step):
    if at >= 60 and step >= 1:
        whole = round(at)
        return f"{whole // 60}:{whole % 60:02}"
    return f"{round(at, 6):g}s"


def grid(shell, total, width, height):
    """The labelled seconds of the ruler, continued behind a lane."""
    x, step = position(total, width), interval(total, width)
    lines = []
    for i in range(int(total / step + 1e-6) + 1):
        lines += [cv.Path.MoveTo(x(i * step), 0), cv.Path.LineTo(x(i * step), height)]
    return cv.Path(lines, paint=ft.Paint(color=palette_for(shell.page).outline_variant, stroke_width=1,
                                         style=ft.PaintingStyle.STROKE))


def playhead(shell, at, height):
    return cv.Line(at, 0, at, height, paint=ft.Paint(color=palette_for(shell.page).danger.fg, stroke_width=1.5))


def ruler(shell, total, t, width, seek, *, key):
    """Click or drag to move the playhead, without changing the selection."""
    palette = palette_for(shell.page)
    x, step, height = position(total, width), interval(total, width), Size.RULER
    lines = []
    for i in range(int(total / step * 5 + 1e-6) + 1):
        at = x(i * step / 5)
        lines += [cv.Path.MoveTo(at, height - (4 if i % 5 else 10)), cv.Path.LineTo(at, height)]
    here = x(t)
    shapes = [cv.Path(lines, paint=ft.Paint(color=palette.outline, stroke_width=1, style=ft.PaintingStyle.STROKE)),
              cv.Path([cv.Path.MoveTo(here - 5, height - 9), cv.Path.LineTo(here + 5, height - 9),
                       cv.Path.LineTo(here, height), cv.Path.Close()], paint=ft.Paint(color=palette.danger.fg))]
    labels = [ft.Container(left=x(i * step) + Space.XS, top=0, content=ft.Text(
        _stamp(i * step, step), max_lines=1, style=text_style(TYPE.badge, color=palette.on_surface_variant)))
        for i in range(int(total / step + 1e-6) + 1) if x(i * step) + 40 <= width]

    def move(e):
        seek(seconds(e.local_position.x, total, width))

    return ft.GestureDetector(key=key, on_tap_up=move, on_pan_update=move, drag_interval=40, mouse_cursor=ft.MouseCursor.CLICK,
                              content=ft.Container(width=width, height=height, bgcolor=palette.card, content=ft.Stack(
                                  width=width, height=height, controls=[cv.Canvas(shapes, width=width, height=height), *labels])))
