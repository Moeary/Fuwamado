"""A shared set of destinations for the side rail and phone bar."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...i18n import tr
from .. import routes
from ..icons import AppIcon, NavIcon
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .phone import show_code

ICONS = {routes.LIBRARY: NavIcon.LIBRARY, routes.VIEWER: NavIcon.STAGE, routes.DESKTOP: NavIcon.DESKTOP,
         routes.TOOLS: NavIcon.TOOLS, routes.SETTINGS: NavIcon.SETTINGS}


@ft.component
def _Phone(shell):
    """Keep the stop/QR shortcut in sight only while the LAN service is running."""
    phone, _ = ft.use_state(shell.phone.state)
    if not phone.running:
        return ft.Container(width=0, height=0)
    return ft.IconButton(icon=AppIcon.QR, icon_color=palette_for(shell.page).success.fg,
                         tooltip=tr("Phone access is on", "手机连接已开启", "スマートフォン接続中"),
                         on_click=lambda _e: show_code(shell))


@ft.component
def _DesktopIcon(shell, selected):
    state, _ = ft.use_state(shell.desktop.state)
    palette = palette_for(shell.page)
    badge = ft.Badge(label=str(len(state.pets)), bgcolor=palette.primary, text_color=palette.on_primary) if state.pets else None
    icon = NavIcon.WALLPAPER if edition.android_wallpaper() else NavIcon.DESKTOP
    return ft.Icon(icon.pick(selected), size=Size.ICON_NAV, badge=badge,
                   color=palette.on_primary_container if selected else palette.on_surface_variant)


def _item(shell, destination: str, *, bar=False) -> ft.Control:
    palette = palette_for(shell.page)
    selected = routes.entry(shell.state.destination) == destination
    short = not bar and shell.state.layout.short
    label = routes.label(destination)
    icon = (_DesktopIcon(shell, selected) if destination == routes.DESKTOP else
            ft.Icon(ICONS[destination].pick(selected), size=Size.ICON_NAV,
                    color=palette.on_primary_container if selected else palette.on_surface_variant))
    return ft.Container(
        key=f"nav-{destination}", expand=bar, width=None if bar else Size.NAV_RAIL,
        height=Size.TOUCH_TARGET if short else Size.NAV_BAR - 1,
        tooltip=ft.Tooltip(label, exclude_from_semantics=not short), ink=True, on_click=lambda _e: shell.enter(destination),
        content=ft.Column(spacing=Space.XS, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                          alignment=ft.MainAxisAlignment.CENTER, controls=[
            ft.Container(width=Size.NAV_INDICATOR_WIDTH, height=Size.NAV_INDICATOR_HEIGHT, border_radius=Radius.FULL,
                         bgcolor=palette.primary_container if selected else None, alignment=ft.Alignment.CENTER, content=icon),
            ft.Text(label, visible=not short, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                    style=text_style(TYPE.meta, color=palette.on_surface if selected else palette.on_surface_variant))]))


def build_bar(shell, *, visible: bool) -> ft.Control:
    palette = palette_for(shell.page)
    return ft.Container(
        visible=visible, height=Size.NAV_BAR, bgcolor=palette.container,
        border=ft.Border.only(top=ft.BorderSide(1, palette.outline_variant)),
        content=ft.Row(spacing=0, controls=[*(_item(shell, d, bar=True) for d in (*routes.primary(), *routes.FOOT)), _Phone(shell)]))


def build_rail(shell, *, visible: bool) -> ft.Control:
    # The settings and connection controls stay reachable even on a short horizontal phone.
    return ft.Container(
        visible=visible, width=Size.NAV_RAIL,
        padding=ft.Padding.symmetric(vertical=Space.XS if shell.state.layout.short else Space.SM),
        content=ft.Column(spacing=0, horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[
            ft.Column(expand=True, spacing=0, scroll=ft.ScrollMode.ADAPTIVE,
                      controls=[_item(shell, d) for d in routes.primary()]),
            _Phone(shell), _item(shell, routes.SETTINGS)]))
