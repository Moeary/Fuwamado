"""The frame of a page (title, actions, body) and the message an empty page shows."""
from __future__ import annotations

import flet as ft

from ...i18n import tr
from ..icons import AppIcon
from ..theme import palette_for, text_style
from ..tokens import TYPE, Size, Space


def page_frame(shell, title: str, body: ft.Control, *, actions: list[ft.Control] | None = None,
               below: ft.Control | None = None, back: bool = False, max_width: float = Size.GRID_MAX_WIDTH) -> ft.Control:
    """``back`` is for a page that was opened from another one."""
    padding = shell.state.layout.page_padding
    label = tr("Back", "返回", "戻る")
    lead = [ft.IconButton(icon=ft.Icon(AppIcon.BACK, semantics_label=label), tooltip=label, key="page-back",
                          on_click=lambda _e: shell.go_back())] if back else []
    rows: list[ft.Control] = [ft.Row(vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=[
        *lead, ft.Text(title, style=text_style(TYPE.page_title_compact), expand=True, max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS),
        *(actions or []),
    ])]
    if below is not None:
        rows.append(below)
    return ft.Container(expand=True, alignment=ft.Alignment.TOP_CENTER, content=ft.Container(
        width=min(max_width, shell.state.layout.content_width),
        padding=ft.Padding.only(left=padding, right=padding, top=Space.LG),
        content=ft.Column(expand=True, spacing=Space.MD, controls=[
            ft.Column(spacing=Space.MD, tight=True, controls=rows),
            ft.Container(expand=True, content=body),
        ]),
    ))


def message(shell, icon: ft.IconData, title: str, text: str = "", *, actions: list[ft.Control] | None = None,
            danger: bool = False) -> ft.Control:
    palette = palette_for(shell.page)
    parts: list[ft.Control] = [
        ft.Icon(icon, size=Size.ICON_EMPTY, color=palette.danger.fg if danger else palette.outline),
        ft.Text(title, style=text_style(TYPE.section_title_compact), text_align=ft.TextAlign.CENTER),
    ]
    if text:
        parts.append(ft.Text(text, style=text_style(TYPE.body, color=palette.on_surface_variant), selectable=danger,
                             text_align=ft.TextAlign.CENTER))  # selectable text with max_lines would keep that many lines free
    if actions:
        parts.append(ft.Row(alignment=ft.MainAxisAlignment.CENTER, spacing=Space.SM, wrap=True, controls=actions))
    return ft.Container(expand=True, alignment=ft.Alignment.CENTER, padding=Space.XL, content=ft.Container(
        width=Size.DIALOG_MAX_WIDTH,
        content=ft.Column(tight=True, spacing=Space.MD, scroll=ft.ScrollMode.AUTO,
                          horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                          controls=parts)))
