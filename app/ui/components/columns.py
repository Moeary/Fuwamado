"""A page of a list and its options: side by side, or one above the other where there is no room."""
from __future__ import annotations

import flet as ft

from ..tokens import Size, Space


def two_columns(shell, main: ft.Control, side: list[ft.Control]) -> ft.Control:
    if not shell.state.layout.side_panel:
        return ft.Column(expand=True, spacing=Space.MD, controls=[
            ft.Container(expand=3, content=main), ft.Container(expand=2, content=ft.Column(scroll=ft.ScrollMode.AUTO, spacing=Space.MD, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=side))])
    return ft.Row(expand=True, spacing=Space.LG, vertical_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
        ft.Container(expand=True, content=main),
        ft.Container(width=Size.INSPECTOR + 40, content=ft.Column(scroll=ft.ScrollMode.AUTO, spacing=Space.MD, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=side))])
