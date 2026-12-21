"""The rectangle that is drawn over the stage while the user drags one."""
from __future__ import annotations

import flet as ft

from ..theme import palette_for
from .kept import Kept, refresh

SMALLEST = 4  # pixels; less is a click


class _Mark(Kept, ft.Container):
    pass


class BoxOverlay(Kept, ft.Stack):
    def __init__(self, page: ft.Page):
        color = palette_for(page).primary
        self._mark = _Mark(visible=False, left=0, top=0, width=0, height=0, border=ft.Border.all(1, color),
                                  bgcolor=ft.Colors.with_opacity(0.15, color))
        self._start = self._end = (0.0, 0.0)
        super().__init__(left=0, top=0, right=0, bottom=0, controls=[self._mark])

    def begin(self, x: float, y: float) -> None:
        self._start = self._end = (x, y)

    def reach(self, x: float, y: float) -> None:
        self._end = (x, y)
        (x0, y0), mark = self._start, self._mark
        mark.left, mark.top, mark.width, mark.height = min(x0, x), min(y0, y), abs(x - x0), abs(y - y0)
        mark.visible = True
        refresh(mark)

    def finish(self) -> tuple[tuple[float, float], tuple[float, float]] | None:
        self._mark.visible = False
        refresh(self._mark)
        (x0, y0), (x1, y1) = self._start, self._end
        return ((x0, y0), (x1, y1)) if max(abs(x1 - x0), abs(y1 - y0)) >= SMALLEST else None
