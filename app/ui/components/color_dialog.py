"""Choosing a background colour for the stage."""
from __future__ import annotations

import re

import flet as ft

from ...i18n import tr
from ..services.dialogs import component_content
from ..stores.app_state import use_shell
from ..theme import palette_for
from ..tokens import PICTURE_SWATCHES, Radius, Size, Space
from .form import text_input

HEX = re.compile(r"#?([0-9a-fA-F]{6})")


def parse(text: str) -> str | None:
    found = HEX.fullmatch(text.strip())
    return f"#{found[1].upper()}" if found else None


@ft.component
def _Form(start: str, on_pick):
    shell = use_shell()
    color, set_color = ft.use_state(start)
    palette = palette_for(shell.page)
    parts = [int(color[i:i + 2], 16) for i in (1, 3, 5)]

    def entered(text: str) -> None:
        if (found := parse(text)) is not None:
            set_color(found)

    def channel(index: int, name: str) -> ft.Control:
        def move(event) -> None:
            changed = [*parts]
            changed[index] = round(event.control.value)
            set_color("#{:02X}{:02X}{:02X}".format(*changed))

        return ft.Row(spacing=Space.SM, controls=[ft.Text(name, width=16), ft.Slider(
            min=0, max=255, value=parts[index], expand=True, padding=0, height=28, on_change=move), ft.Text(str(parts[index]), width=32)])

    def swatch(value: str) -> ft.Control:
        on = value == color
        return ft.Container(width=32, height=32, bgcolor=value, border_radius=Radius.CONTROL, on_click=lambda _e: set_color(value), tooltip=value,
                            border=ft.Border.all(2 if on else 1, palette.primary if on else palette.outline_variant))

    def done(_event) -> None:
        shell.typing = False
        shell.page.pop_dialog()
        on_pick(color)

    return ft.Column(tight=True, spacing=Space.MD, controls=[
        ft.Container(height=56, bgcolor=color, border_radius=Radius.CONTROL, border=ft.Border.all(1, palette.outline_variant)),
        ft.Row(wrap=True, spacing=Space.SM, run_spacing=Space.SM, controls=[swatch(v) for v in PICTURE_SWATCHES]),
        *(channel(i, name) for i, name in enumerate("RGB")),
        text_input(shell, tr("Hex", "十六进制", "16 進数"), color, entered, width=140, key=f"hex:{color}"),
        ft.Row(alignment=ft.MainAxisAlignment.END, controls=[
            ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.page.pop_dialog()),
            ft.FilledButton(tr("Use", "使用", "使う"), on_click=done)])])


def show_color(shell, start: str, on_pick) -> None:
    """``on_pick("#RRGGBB")``"""
    shell.page.show_dialog(ft.AlertDialog(
        modal=True, title=ft.Text(tr("Background colour", "背景颜色", "背景色")),
        content=ft.Container(width=Size.SMALL_DIALOG, content=component_content(_Form, parse(start) or PICTURE_SWATCHES[0], on_pick))))
