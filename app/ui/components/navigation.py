"""The navigation rail: library and preview on top, settings at the foot."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from .. import routes
from ..icons import NavIcon, StateIcon
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space

ICONS = {routes.LIBRARY: NavIcon.LIBRARY, routes.VIEWER: NavIcon.VIEWER, routes.EDITOR: NavIcon.EDITOR,
         routes.EXTRACT: NavIcon.EXTRACT, routes.TOOLS: NavIcon.TOOLS, routes.SETTINGS: NavIcon.SETTINGS}


def _foot_item(shell, destination: str) -> ft.Control:
    """Flutter's rail cannot split its destinations, so the foot is drawn to look like them."""
    palette = palette_for(shell.page)
    selected = shell.state.destination == destination
    extended = shell.state.layout.rail_extended
    color = palette.on_surface if selected else palette.on_surface_variant
    pill = ft.Container(
        width=Size.NAV_INDICATOR_WIDTH, height=Size.NAV_INDICATOR_HEIGHT, border_radius=Radius.FULL,
        bgcolor=palette.primary_container if selected else None, alignment=ft.Alignment.CENTER,
        content=ft.Icon(ICONS[destination].pick(selected), size=Size.ICON_NAV))
    label = ft.Text(routes.label(destination), style=text_style(TYPE.label if extended else TYPE.meta, color=color))
    parts = [pill, label]
    return ft.Container(
        width=shell.state.layout.nav_width - (2 * Space.MD if extended else 0),
        padding=ft.Padding.symmetric(vertical=Space.SM),
        on_click=lambda _e: shell.select(destination),
        content=ft.Row(spacing=Space.XS, controls=parts) if extended else
        ft.Column(tight=True, spacing=Space.XS, horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=parts),
    )


def build_rail(shell) -> ft.NavigationRail:
    state = shell.state
    view = state.layout
    extended = view.rail_extended

    def on_change(event: ft.Event) -> None:
        index = event.control.selected_index
        if index is not None and 0 <= index < len(routes.PRIMARY):
            shell.select(routes.PRIMARY[index])

    toggle = ft.IconButton(
        icon=StateIcon.RAIL.pick(extended),
        tooltip=tr("Collapse the sidebar", "收起侧栏", "サイドバーを折りたたむ") if extended
        else tr("Expand the sidebar", "展开侧栏", "サイドバーを展開"),
        on_click=lambda _e: shell.toggle_rail(),
        visible=view.can_extend,
    )
    leading = ft.Container(
        width=view.nav_width - 2 * Space.MD,
        padding=ft.Padding.symmetric(vertical=Space.SM),
        content=ft.Row(alignment=ft.MainAxisAlignment.SPACE_BETWEEN, controls=[
            ft.Text("Fuwamado", style=text_style(TYPE.subtitle)), toggle]),
    ) if extended else toggle
    return ft.NavigationRail(
        selected_index=routes.PRIMARY.index(state.destination) if state.destination in routes.PRIMARY else None,
        extended=extended,
        label_type=None if extended else ft.NavigationRailLabelType.ALL,
        min_width=Size.NAV_RAIL,
        min_extended_width=Size.NAV_RAIL_EXTENDED,
        group_alignment=-1.0,
        leading=leading,
        trailing=ft.Container(padding=ft.Padding.only(bottom=Space.MD),
                              content=ft.Column(tight=True, controls=[_foot_item(shell, d) for d in routes.FOOT])),
        pin_trailing_to_bottom=True,
        on_change=on_change,
        destinations=[
            ft.NavigationRailDestination(
                icon=ICONS[d].rest, selected_icon=ICONS[d].active, label=routes.label(d))
            for d in routes.PRIMARY
        ],
    )
