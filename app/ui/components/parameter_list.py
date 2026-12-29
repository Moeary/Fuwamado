"""All parameters of a Live2D model with a slider each.

A plain control the editor keeps: a pose changes a hundred values at once,
which must not render the page again.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

import flet as ft

from ..icons import AppIcon
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .kept import Kept, refresh

VALUE_WIDTH = 52
ROW_HEIGHT = 46


class ParameterList(Kept, ft.ListView):
    """``on_drag(id, value)`` while a slider moves, ``on_drop()`` when it is let go, ``on_pick(id)`` for a click."""

    def __init__(self, page: ft.Page, parameters: Iterable[Mapping], *, on_drag: Callable[[str, float], None],
                 on_drop: Callable[[], None], on_pick: Callable[[str], None]):
        self._host = page
        self._on_drag, self._on_drop, self._on_pick = on_drag, on_drop, on_pick
        self._sliders: dict[str, ft.Slider] = {}
        self._numbers: dict[str, ft.Text] = {}
        self._values: dict[str, float] = {}
        self._locks: dict[str, ft.Icon] = {}
        self._rows: dict[str, ft.Container] = {}
        self._texts: dict[str, str] = {}
        self._dragged = ""
        rows = [self._row(p) for p in parameters]
        self._displayed = set(self._rows)
        super().__init__(expand=True, controls=rows, item_extent=ROW_HEIGHT)

    def _row(self, parameter: Mapping) -> ft.Control:
        identifier, name = parameter["id"], parameter.get("name") or parameter["id"]
        low, high = float(parameter["min"]), float(parameter["max"])
        value = float(parameter["default"])
        self._values[identifier] = value
        palette = palette_for(self._host)
        slider = self._sliders[identifier] = ft.Slider(
            min=low, max=max(high, low + 1e-6), value=value, disabled=high <= low, expand=True, padding=0, height=22,
            on_change=lambda e: self._dragging(identifier, e.control.value), on_change_end=lambda _e: self._dropped())
        text = self._numbers[identifier] = ft.Text(f"{value:.2f}", width=VALUE_WIDTH, text_align=ft.TextAlign.RIGHT,
                                                  style=text_style(TYPE.meta, color=palette.on_surface_variant))
        self._texts[identifier] = f"{identifier} {name}".casefold()
        title = name if name == identifier else f"{name}  ·  {identifier}"
        lock = self._locks[identifier] = ft.Icon(AppIcon.LOCK, size=Size.ICON_SM, color=palette.primary, visible=False)
        self._rows[identifier] = ft.Container(
            data=identifier, height=ROW_HEIGHT, border_radius=Radius.CONTROL, tooltip=f"{identifier}  {low:g} … {high:g}",
            padding=ft.Padding.symmetric(horizontal=Space.SM), on_click=lambda _e: self._on_pick(identifier),
            content=ft.Column(spacing=0, tight=True, controls=[
                ft.Row(spacing=Space.XS, controls=[lock, ft.Text(
                    title, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.meta))]),
                ft.Row(spacing=Space.XS, height=22, controls=[slider, text])]))
        return self._rows[identifier]

    def _dragging(self, identifier: str, value: float) -> None:
        self._dragged = identifier
        self._values[identifier] = value
        self._numbers[identifier].value = f"{value:.2f}"
        refresh(self._numbers[identifier])
        self._on_drag(identifier, value)

    def _dropped(self) -> None:
        self._dragged = ""
        self._on_drop()

    def value(self, identifier: str) -> float:
        # The thumb can skip subpixel changes. A numeric edit needs the exact value.
        return self._values[identifier]

    def set_values(self, values: Mapping[str, float]) -> None:
        """Show a pose. Only rows that differ are sent."""
        changed = []
        for identifier, value in values.items():
            slider = self._sliders.get(identifier)
            if slider is None or identifier == self._dragged:
                continue
            value = max(slider.min, min(slider.max, value))
            self._values[identifier] = value
            if abs((slider.value or 0) - value) > (slider.max - slider.min) / 500:
                slider.value = value
                if identifier in self._displayed:
                    changed.append(slider)
            text = f"{value:.2f}"
            if self._numbers[identifier].value != text:
                self._numbers[identifier].value = text
                if identifier in self._displayed:
                    changed.append(self._numbers[identifier])
        refresh(*changed)

    def show(self, *, search: str = "", only: Iterable[str] | None = None, selected: str = "",
             related: Iterable[str] = (), held: Iterable[str] = ()) -> int:
        """Filter and mark the rows; gives the number shown."""
        words, only, related = search.casefold().split(), None if only is None else set(only), set(related)
        palette = palette_for(self._host)
        shown = []
        held = set(held)
        for identifier, row in self._rows.items():
            if all(w in self._texts[identifier] for w in words) and (only is None or identifier in only):
                shown.append(row)
            self._locks[identifier].visible = identifier in held
            row.bgcolor = palette.primary_container if identifier == selected else (
                palette.info.bg if identifier in held else palette.warning.bg if identifier in related else None)
        self._displayed = {row.data for row in shown}
        self.controls = shown
        refresh(self)
        return len(shown)

    async def reveal(self, identifier: str) -> None:
        """Scroll to a row that the present filter shows."""
        index = next((i for i, row in enumerate(self.controls) if row.data == identifier), None)
        if index is not None:
            try:
                await self.scroll_to(offset=max(0, (index - 2) * ROW_HEIGHT), duration=200)
            except RuntimeError:
                pass
