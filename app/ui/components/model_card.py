"""One model of the library grid: a still picture, its name and format."""
from __future__ import annotations

import flet as ft

from ...core.models import LibraryEntry
from ...i18n import tr
from ...presentation.library_view import kind_label
from ..icons import AppIcon, StateIcon
from ..services import pictures
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space

ASPECT = 0.7  # width ÷ height of the whole card


def _picture(shell, entry: LibraryEntry) -> ft.Control:
    palette = palette_for(shell.page)
    thumbnails = shell.library.thumbnails
    if path := thumbnails.cached(entry):
        return ft.Image(src=pictures.source(path), fit=ft.BoxFit.CONTAIN, expand=True, gapless_playback=True)
    runtimes = shell.state.runtimes
    if runtimes is not None and (thumbnails.failed(entry) or not runtimes.plays(entry.kind)):
        return ft.Icon(AppIcon.NO_PICTURE, size=Size.ICON_EMPTY, color=palette.outline)
    return ft.Icon(AppIcon.MODEL, size=Size.ICON_EMPTY, color=palette.outline_variant)


def model_card(shell, entry: LibraryEntry) -> ft.Control:
    palette = palette_for(shell.page)
    return ft.Container(
        key=f"model:{entry.id}",
        bgcolor=palette.card,
        border=ft.Border.all(1, palette.outline_variant),
        border_radius=Radius.CARD,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        ink=True,
        tooltip=entry.path,
        on_click=lambda _e: shell.page.run_task(shell.open_model, entry.path),
        content=ft.Column(spacing=0, controls=[
            ft.Container(expand=True, alignment=ft.Alignment.CENTER, bgcolor=palette.cover_placeholder,
                         padding=Space.SM, content=_picture(shell, entry)),
            ft.Container(padding=ft.Padding.only(left=Space.MD, right=Space.XS, top=Space.XS, bottom=Space.XS),
                         content=ft.Row(spacing=0, controls=[
                             ft.Column(expand=True, spacing=0, tight=True, controls=[
                                 ft.Text(entry.name, style=text_style(TYPE.card_title), max_lines=1,
                                         overflow=ft.TextOverflow.ELLIPSIS),
                                 ft.Text(f"{kind_label(entry.kind)} · {entry.folder_name}", max_lines=1,
                                         style=text_style(TYPE.meta, color=palette.on_surface_variant),
                                         overflow=ft.TextOverflow.ELLIPSIS),
                             ]),
                             ft.IconButton(
                                 icon=StateIcon.FAVORITE.pick(entry.favorite),
                                 icon_color=palette.danger.fg if entry.favorite else palette.outline,
                                 icon_size=Size.ICON,
                                 tooltip=tr("Remove from favorites", "取消收藏", "お気に入りから外す") if entry.favorite
                                 else tr("Add to favorites", "收藏", "お気に入りに追加"),
                                 on_click=lambda _e: shell.page.run_task(shell.library.toggle_favorite, entry),
                             ),
                         ])),
        ]),
    )
