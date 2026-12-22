"""The other models of the library, or of the opened source, in a row below the stage."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...core.models import IMAGE
from ..icons import AppIcon
from ..services import pictures
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space

AROUND = 40  # pictures on each side of the present one; the row moves along
EXTENT = Size.FILM + Space.SM


def _face(shell, neighbour) -> ft.Control:
    palette = palette_for(shell.page)
    path = None
    if neighbour.entry is not None:
        path = shell.library.thumbnails.cached(neighbour.entry)
    elif neighbour.item.kind == IMAGE and not edition.remote():  # there every picture would be sent in full
        path = neighbour.path
    if path:
        return ft.Image(src=pictures.source(path), fit=ft.BoxFit.CONTAIN, expand=True, cache_width=2 * Size.FILM, gapless_playback=True,
                        error_content=ft.Icon(AppIcon.PICTURE, color=palette.outline))
    icon = AppIcon.PICTURE if neighbour.item is not None and neighbour.item.kind == IMAGE else AppIcon.MODEL
    return ft.Column(spacing=0, alignment=ft.MainAxisAlignment.CENTER, horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[
        ft.Icon(icon, size=Size.ICON, color=palette.outline),
        ft.Text(neighbour.name.rsplit("/", 1)[-1], max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.badge, color=palette.on_surface_variant))])


@ft.component
def Filmstrip():
    shell = use_shell()
    ft.use_state(shell.library.state)  # thumbnails arrive one by one
    ft.use_state(shell.viewer.state)
    row = ft.use_ref()
    palette = palette_for(shell.page)
    everything = shell.viewing.neighbours()
    place = shell.viewing.place(everything)
    first = max(0, (place or 0) - AROUND)
    shown = everything[first:first + 2 * AROUND + 1]

    async def scroll() -> None:
        if place is not None and row.current is not None:
            width = shell.state.layout.content_width
            try:
                await row.current.scroll_to(offset=max(0, (place - first + 0.5) * EXTENT - width / 2), duration=200)
            except RuntimeError:  # the page changed meanwhile
                pass

    ft.use_effect(scroll, [shell.viewer.state.origin])

    def tile(index: int, neighbour) -> ft.Control:
        on = index == place
        return ft.Container(
            key=neighbour.path, width=Size.FILM, height=Size.FILM, bgcolor=palette.cover_placeholder, border_radius=Radius.CONTROL, padding=Space.XXS,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS, border=ft.Border.all(2, palette.primary if on else palette.cover_placeholder),
            tooltip=neighbour.name, on_click=None if on else lambda _e: shell.page.run_task(shell.viewing.go, neighbour), content=_face(shell, neighbour))

    return ft.Container(bgcolor=palette.surface, height=Size.FILM + Space.MD, padding=ft.Padding.only(left=Space.MD, right=Space.MD, bottom=Space.MD),
                        content=ft.ListView(ref=row, horizontal=True, expand=True, spacing=Space.SM,
                                            controls=[tile(first + i, n) for i, n in enumerate(shown)]))
