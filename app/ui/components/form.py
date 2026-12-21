"""Rows and groups for pages made of options: settings, extraction, exports."""
from __future__ import annotations

import flet as ft

from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Space


def card(shell, controls: list[ft.Control], *, expand: bool = False, spacing: float = Space.MD) -> ft.Container:
    palette = palette_for(shell.page)
    return ft.Container(bgcolor=palette.card, border=ft.Border.all(1, palette.outline_variant),
                        border_radius=Radius.CARD, padding=Space.LG, expand=expand,
                        content=ft.Column(tight=not expand, expand=expand, spacing=spacing, controls=controls))


def group(shell, title: str, rows: list[ft.Control]) -> ft.Control:
    palette = palette_for(shell.page)
    return ft.Column(tight=True, spacing=Space.SM, controls=[
        ft.Text(title, style=text_style(TYPE.label, color=palette.on_surface_variant)),
        ft.Container(bgcolor=palette.card, border=ft.Border.all(1, palette.outline_variant), border_radius=Radius.CARD,
                     padding=ft.Padding.symmetric(horizontal=Space.LG, vertical=Space.SM),
                     content=ft.Column(tight=True, spacing=0, controls=rows)),
    ])


def row(shell, title: str, control: ft.Control | None = None, hint: str = "") -> ft.Control:
    palette = palette_for(shell.page)
    texts = [ft.Text(title, style=text_style(TYPE.body))]
    if hint:
        texts.append(ft.Text(hint, style=text_style(TYPE.meta, color=palette.on_surface_variant), selectable=True))
    return ft.Container(padding=ft.Padding.symmetric(vertical=Space.SM), content=ft.Row(spacing=Space.LG, controls=[
        ft.Column(expand=True, tight=True, spacing=Space.XXS, controls=texts), *([control] if control else [])]))


def choice(value, options: dict, on_change, *, disabled: bool = False) -> ft.Control:
    """Exactly one of a few values; ``options`` maps each value to its label."""
    keys = {str(v): v for v in options}
    return ft.SegmentedButton(
        selected=[str(value)], show_selected_icon=False, disabled=disabled,
        segments=[ft.Segment(value=str(v), label=label) for v, label in options.items()],
        on_change=lambda e: on_change(keys[next(iter(e.control.selected))]))


def badge(shell, text: str, kind: str = "info", tooltip: str = "") -> ft.Control:
    palette = palette_for(shell.page)
    role = {"success": palette.success, "warning": palette.warning, "error": palette.danger}.get(kind, palette.info)
    return ft.Container(bgcolor=role.bg, border_radius=Radius.BADGE, tooltip=tooltip or None,
                        padding=ft.Padding.symmetric(horizontal=Space.SM, vertical=Space.XXS),
                        content=ft.Text(text, style=text_style(TYPE.badge, color=role.fg)))


def note(shell, text: str, *, lines: int | None = None, selectable: bool = False) -> ft.Text:
    """Small secondary text."""
    return ft.Text(text, style=text_style(TYPE.meta, color=palette_for(shell.page).on_surface_variant),
                   max_lines=lines, overflow=ft.TextOverflow.ELLIPSIS if lines else None, selectable=selectable)
