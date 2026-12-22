"""The navigation: a rail with library and stage on top and settings at the foot, or a bar on a phone."""
from __future__ import annotations

import flet as ft

from .. import routes
from ..icons import NavIcon
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space

ICONS = {routes.LIBRARY: NavIcon.LIBRARY, routes.VIEWER: NavIcon.STAGE, routes.SETTINGS: NavIcon.SETTINGS}


def _item(shell, destination: str, **place) -> ft.Control:
    """Flutter's rail cannot split its destinations, so the foot is drawn to look like them; so is the bar of a phone."""
    palette = palette_for(shell.page)
    selected = routes.entry(shell.state.destination) == destination
    return ft.Container(
        **place, on_click=lambda _e: shell.enter(destination),
        content=ft.Column(tight=True, spacing=Space.XS, horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[
            ft.Container(
                width=Size.NAV_INDICATOR_WIDTH, height=Size.NAV_INDICATOR_HEIGHT, border_radius=Radius.FULL,
                bgcolor=palette.primary_container if selected else None, alignment=ft.Alignment.CENTER,
                content=ft.Icon(ICONS[destination].pick(selected), size=Size.ICON_NAV)),
            ft.Text(routes.label(destination), style=text_style(
                TYPE.meta, color=palette.on_surface if selected else palette.on_surface_variant))]))


def build_bar(shell, *, visible: bool) -> ft.Control:
    palette = palette_for(shell.page)
    return ft.Container(
        visible=visible, height=Size.NAV_BAR, bgcolor=palette.container, border=ft.Border.only(top=ft.BorderSide(1, palette.outline_variant)),
        content=ft.Row(spacing=0, controls=[_item(shell, d, expand=True) for d in (*routes.PRIMARY, *routes.FOOT)]))


def build_rail(shell, *, visible: bool) -> ft.NavigationRail:
    entry = routes.entry(shell.state.destination)

    def on_change(event: ft.Event) -> None:
        index = event.control.selected_index
        if index is not None and 0 <= index < len(routes.PRIMARY):
            shell.enter(routes.PRIMARY[index])

    return ft.NavigationRail(
        visible=visible,
        selected_index=routes.PRIMARY.index(entry) if entry in routes.PRIMARY else None,
        label_type=ft.NavigationRailLabelType.ALL,
        min_width=Size.NAV_RAIL,
        group_alignment=-1.0,
        leading=ft.Container(height=Space.SM),
        trailing=ft.Container(padding=ft.Padding.only(bottom=Space.MD),
                              content=ft.Column(tight=True, controls=[
                                  _item(shell, d, width=Size.NAV_RAIL, padding=ft.Padding.symmetric(vertical=Space.SM)) for d in routes.FOOT])),
        pin_trailing_to_bottom=True,
        on_change=on_change,
        destinations=[ft.NavigationRailDestination(icon=ICONS[d].rest, selected_icon=ICONS[d].active, label=routes.label(d))
                      for d in routes.PRIMARY],
    )
