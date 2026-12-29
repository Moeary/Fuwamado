"""Tool pages with a queue and its options. Small windows scroll as one page."""
from __future__ import annotations

import flet as ft

from ..tokens import Size, Space


def two_columns(shell, main: ft.Control, side: list[ft.Control]) -> ft.Control:
    layout = shell.state.layout
    if not layout.wide_page:
        # A fixed queue viewport keeps a long list bounded. Options and logs still
        # scroll into reach when the keyboard covers the bottom of a phone.
        return ft.Column(expand=True, spacing=Space.MD, scroll=ft.ScrollMode.AUTO,
                         horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
                             ft.Container(height=layout.tool_height, content=main), *side])
    return ft.Row(expand=True, spacing=Space.LG, vertical_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        ft.Container(expand=True, content=main),
        ft.Container(width=Size.SMALL_DIALOG, content=ft.Column(
            scroll=ft.ScrollMode.AUTO, spacing=Space.MD, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=side))])


def tool_row(shell, key: str, title: list[ft.Control], actions: list[ft.Control]) -> ft.Control:
    """Wrap status and commands below a long filename before the filename disappears."""
    if shell.state.layout.narrow_tool:
        return ft.Column(key=key, tight=True, spacing=Space.XS, controls=[
            ft.Row(spacing=Space.SM, controls=title),
            ft.Row(wrap=True, spacing=Space.XS, run_spacing=0, controls=actions)])
    return ft.Row(key=key, spacing=Space.SM, controls=[*title, *actions])


def add_buttons(shell, actions: list[ft.Control]) -> list[ft.Control]:
    """Compact folder/file shortcuts for a populated queue."""
    if not shell.state.layout.narrow_tool:
        return actions
    return [ft.IconButton(icon=ft.Icon(b.icon, semantics_label=b.content), tooltip=b.content,
                          disabled=b.disabled, on_click=b.on_click) for b in actions]
