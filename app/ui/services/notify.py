"""Notices at the bottom of the window (SnackBar)."""
from __future__ import annotations

from collections.abc import Callable

import flet as ft

from ..icons import AppIcon
from ..theme import palette_for, text_style
from ..tokens import TYPE, Size, Space

_ICONS = {"success": AppIcon.SUCCESS, "warning": AppIcon.WARNING, "error": AppIcon.ERROR, "info": AppIcon.INFO}


def notice(page: ft.Page, kind: str, title: str, content: str = "", action: str = "",
           on_action: Callable[[], None] | None = None, *, duration_ms: int = 4000,
           above: float | None = None) -> None:
    """``above``: over the navigation of a phone, that high and as wide as the page."""
    palette = palette_for(page)
    # The bar has inverse colors, so the badge background (light on dark, dark on light) is the readable one.
    color = {"success": palette.success, "warning": palette.warning, "error": palette.danger}.get(kind, palette.info).bg
    texts = [ft.Text(title, style=text_style(TYPE.label, color=palette.on_inverse_surface))]
    if content:
        texts.append(ft.Text(content, style=text_style(TYPE.meta, color=palette.on_inverse_surface), max_lines=4,
                             overflow=ft.TextOverflow.ELLIPSIS))
    page.show_dialog(ft.SnackBar(
        behavior=ft.SnackBarBehavior.FLOATING,
        width=Size.DIALOG_MAX_WIDTH if above is None else None,
        margin=None if above is None else ft.Margin.only(left=Space.MD, right=Space.MD, bottom=above + Space.SM),
        show_close_icon=True,
        duration=ft.Duration(milliseconds=duration_ms),
        action=ft.SnackBarAction(label=action, text_color=palette.inverse_primary, on_click=lambda _e: on_action()) if on_action else None,
        content=ft.Row(spacing=Space.MD, controls=[
            ft.Icon(_ICONS.get(kind, AppIcon.INFO), color=color, size=Size.ICON_LG),
            ft.Column(spacing=0, tight=True, expand=True, controls=texts),
        ]),
    ))
