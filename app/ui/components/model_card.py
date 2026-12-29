"""One model of the library: a still picture, its title, format and source.

A card of the grid, or with ``PosterSpace`` a poster; a single model has its details beside or below the picture.
"""
from __future__ import annotations

import flet as ft

from ... import edition
from ...core.library_schema import LINKED, MANAGED, RECEIVED
from ...core.models import LibraryEntry
from ...i18n import tr
from ...presentation.library_view import kind_label
from ..icons import AppIcon, StateIcon
from ..layout import PosterSpace
from ..services import pictures
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .form import badge

ASPECT = 0.7  # width ÷ height of the whole card
MISSING = "missing"
SOURCES = (LINKED, MANAGED, RECEIVED, MISSING)

_SOURCE_ICONS = {LINKED: AppIcon.LINKED, MANAGED: AppIcon.MANAGED, RECEIVED: AppIcon.UPLOAD, MISSING: AppIcon.OFFLINE}


def source_label(source: str) -> str:
    return {
        LINKED: tr("External", "外部", "外部"),
        MANAGED: tr("In library", "库内", "ライブラリ内"),
        RECEIVED: tr("Received", "已接收", "受信済み"),
        MISSING: tr("Unavailable", "不可用", "利用不可"),
    }[source]


def _picture(shell, entry: LibraryEntry, poster: PosterSpace | None = None) -> ft.Control:
    palette = palette_for(shell.page)
    thumbnails = shell.library.thumbnails
    if path := thumbnails.cached(entry):
        # A picture without a size is never enlarged; on a poster it grows up to a limit.
        limit = poster.picture if poster else None
        return ft.Image(src=pictures.source(path), fit=ft.BoxFit.CONTAIN, expand=True, gapless_playback=True, width=limit, height=limit)
    runtimes = shell.state.runtimes
    if entry.missing or runtimes is not None and (thumbnails.failed(entry) or not runtimes.plays(entry.kind)):
        icon = ft.Icon(AppIcon.NO_PICTURE, size=Size.ICON_EMPTY, color=palette.outline)
        text = tr("No preview", "没有预览图", "プレビューなし")
    else:
        icon = ft.Icon(AppIcon.MODEL, size=Size.ICON_EMPTY, color=palette.outline_variant)
        text = tr("Preparing the preview…", "正在准备预览图…", "プレビューを準備中…")
    if poster is None or entry.missing:  # a missing file has its badge
        return icon
    return ft.Column(tight=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[
        icon, ft.Text(text, style=text_style(TYPE.meta, color=palette.on_surface_variant))])


def _tags(entry: LibraryEntry) -> str:
    return " ".join(f"#{tag}" for tag in entry.tags)


def _tooltip(entry: LibraryEntry) -> str:
    """The path, and what the card has no room for."""
    lines = [entry.path if entry.storage == LINKED and not edition.remote() else entry.title]
    if entry.alias and entry.alias != entry.name:
        lines.append(tr(f"Original name: {entry.name}", f"原名：{entry.name}", f"元の名前：{entry.name}"))
    if entry.tags:
        lines.append(_tags(entry))
    if entry.storage != LINKED:
        lines.append(source_label(entry.storage))
    if entry.missing:
        lines.append(tr("File not found. Click to manage.", "找不到文件，点击管理。", "ファイルが見つかりません。クリックして管理。"))
    return "\n".join(lines)


def _place_label(shell) -> ft.Control:
    """The menu's button where there is room to say what it does."""
    palette = palette_for(shell.page)
    return ft.Container(
        height=Size.ROW_DESKTOP, bgcolor=palette.card, border=ft.Border.all(1, palette.outline_variant), border_radius=Radius.CONTROL,
        padding=ft.Padding.symmetric(horizontal=Space.MD), content=ft.Row(tight=True, spacing=Space.SM, controls=[
            ft.Icon(AppIcon.DESKTOP, size=Size.ICON, color=palette.primary),
            ft.Text(tr("Put on desktop", "放到桌面", "デスクトップに表示"), style=text_style(TYPE.label, color=palette.primary), max_lines=1)]))


def _cover(shell, entry: LibraryEntry, poster: PosterSpace | None = None) -> ft.Control:
    palette = palette_for(shell.page)
    corner = Space.SM if poster else 0
    favorite = (tr("Remove from favorites", "取消收藏", "お気に入りから外す") if entry.favorite
                else tr("Add to favorites", "收藏", "お気に入りに追加"))
    layers: list[ft.Control] = [
        ft.Container(alignment=ft.Alignment.CENTER, bgcolor=palette.cover_placeholder, padding=poster.margin if poster else Space.SM,
                     content=ft.Container(content=_picture(shell, entry, poster), opacity=.4 if entry.missing else 1)),
        ft.Container(top=corner, right=corner, content=ft.IconButton(
            icon=ft.Icon(StateIcon.FAVORITE.pick(entry.favorite), semantics_label=favorite),
            icon_color=palette.danger.fg if entry.favorite else palette.on_surface_variant,
            icon_size=Size.ICON,
            tooltip=favorite,
            on_click=lambda _e: shell.page.run_task(shell.library.toggle_favorite, entry))),
    ]
    if entry.missing:
        layers.append(ft.Container(left=Space.SM, bottom=Space.SM, content=badge(shell, source_label(MISSING), "warning")))
    elif not edition.remote() and not shell.state.placing:
        from .desktop_dialog import layer_names

        layers.append(ft.Container(left=corner, top=corner, content=ft.PopupMenuButton(
            key=f"place:{entry.id}", icon=None if poster and poster.labels else ft.Icon(
                AppIcon.DESKTOP, semantics_label=tr("Play on desktop", "直接放到桌面", "デスクトップで再生")),
            icon_size=Size.ICON, icon_color=palette.on_surface_variant,
            content=_place_label(shell) if poster and poster.labels else None,
            tooltip=tr("Play on desktop", "直接放到桌面", "デスクトップで再生"), items=[
                ft.PopupMenuItem(content=label, on_click=lambda _e, m=mode: shell.page.run_task(shell.desktop.place_entry, entry, m))
                for mode, label in layer_names().items()])))
    return ft.Stack(expand=True, fit=ft.StackFit.EXPAND, controls=layers)


def _no_tags() -> str:
    return tr("No tags", "暂无标签", "タグなし")


def _caption(shell, entry: LibraryEntry, place: str, manage) -> ft.Control:
    """Below a poster. Always three lines, so that the pictures of a row end at the same height."""
    palette = palette_for(shell.page)
    parts = [kind_label(entry.kind), place]
    if entry.opens:
        parts.append(tr(f"opened {entry.opens}×", f"已打开 {entry.opens} 次", f"表示 {entry.opens} 回"))

    def line(text: str, color: str) -> ft.Text:
        return ft.Text(text, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.meta, color=color))

    facts = line(" · ".join(p for p in parts if p), palette.on_surface_variant)
    facts.expand = True
    return ft.Container(
        padding=ft.Padding.only(left=Space.LG, right=Space.SM, top=Space.MD, bottom=Space.MD),
        content=ft.Row(spacing=Space.SM, controls=[
            ft.Column(expand=True, tight=True, spacing=Space.XXS, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
                ft.Text(entry.title, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(
                    TYPE.subtitle, color=palette.on_surface_variant if entry.missing else palette.on_surface)),
                ft.Row(spacing=Space.XS, controls=[
                    ft.Icon(_SOURCE_ICONS[entry.storage], size=Size.ICON_SM, color=palette.on_surface_variant,
                            semantics_label=source_label(entry.storage)), facts]),
                line(_tags(entry) or _no_tags(), palette.primary if entry.tags else palette.on_surface_variant)]),
            ft.IconButton(key=f"edit:{entry.id}", icon=ft.Icon(AppIcon.EDIT, size=Size.ICON, semantics_label=tr(
                            "Edit name and tags", "编辑名称与标签", "名前とタグを編集")),
                          tooltip=tr("Edit name and tags", "编辑名称与标签", "名前とタグを編集"), on_click=manage)]))


def _open_label(shell) -> str:
    return (tr("Choose this model", "选择这个模型", "このモデルを選ぶ") if shell.state.placing
            else tr("Open on stage", "去舞台播放", "ステージで開く"))


def _action(shell, entry: LibraryEntry, manage, activate) -> ft.Control:
    """Below the caption of a single model on a phone, in reach of the thumb."""
    button = (ft.FilledButton(tr("Manage", "管理", "管理"), icon=AppIcon.EDIT, height=Size.TOUCH_TARGET, on_click=manage) if entry.missing
              else ft.FilledButton(_open_label(shell), icon=AppIcon.START, height=Size.TOUCH_TARGET, on_click=activate))
    return ft.Container(padding=ft.Padding.only(left=Space.LG, right=Space.LG, bottom=Space.LG), content=ft.Row(controls=[
        ft.Container(expand=True, content=button)]))


def _details(shell, entry: LibraryEntry, width: float, manage, activate) -> ft.Control:
    """Beside the picture of a single model: the facts scroll, the buttons stay in reach.

    Without a width they stand below the picture, which takes the height they leave.
    """
    palette = palette_for(shell.page)
    beside = bool(width)
    touch = None if beside else Size.TOUCH_TARGET

    def fact(label: str, value: str, lines: int = 1) -> ft.Control:
        return ft.Container(
            padding=ft.Padding.symmetric(vertical=Space.MD), border=ft.Border.only(top=ft.BorderSide(1, palette.outline_variant)),
            content=ft.Row(spacing=Space.LG, vertical_alignment=ft.CrossAxisAlignment.START, controls=[
                ft.Text(label, style=text_style(TYPE.body, color=palette.on_surface_variant)),
                ft.Text(value, expand=True, max_lines=lines, overflow=ft.TextOverflow.ELLIPSIS, text_align=ft.TextAlign.RIGHT,
                        style=text_style(TYPE.body))]))

    facts = [fact(tr("Format", "格式", "形式"), kind_label(entry.kind)),
             fact(tr("Source", "来源", "保存元"), source_label(entry.storage))]
    if entry.storage == LINKED and entry.folder_name:
        facts.append(fact(tr("Folder", "所在文件夹", "フォルダー"), entry.folder_name))
    if entry.alias and entry.alias != entry.name:
        facts.append(fact(tr("Original name", "原名", "元の名前"), entry.name))
    facts += [fact(tr("Opened", "打开次数", "表示回数"), tr(f"{entry.opens}×", f"{entry.opens} 次", f"{entry.opens} 回")
                   if entry.opens else tr("Not yet", "尚未打开", "未表示")),
              fact(tr("Tags", "标签", "タグ"), _tags(entry) or _no_tags(), 3)]

    tip = tr("Edit name and tags", "编辑名称与标签", "名前とタグを編集")
    if entry.missing:
        buttons: list[ft.Control] = [
            ft.Text(tr("The file was not found. It may have been moved or deleted.", "找不到模型文件，可能已被移动或删除。",
                       "ファイルが見つかりません。移動または削除された可能性があります。"),
                    style=text_style(TYPE.meta, color=palette.warning.fg)),
            ft.FilledButton(tr("Manage", "管理", "管理"), key=f"edit:{entry.id}", icon=AppIcon.EDIT, height=touch, tooltip=tip,
                            on_click=manage)]
    else:
        buttons = [ft.FilledButton(_open_label(shell), icon=AppIcon.START, height=touch, expand=None if beside else True,
                                   on_click=activate),
                   ft.OutlinedButton(tr("Edit", "编辑", "編集"), key=f"edit:{entry.id}", icon=AppIcon.EDIT, height=touch, tooltip=tip,
                                     on_click=manage)]
        if not beside:
            buttons = [ft.Row(spacing=Space.SM, controls=buttons)]
    return ft.Container(width=width or None, padding=Space.LG, content=ft.Column(
        tight=not beside, spacing=Space.MD, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
            ft.Column(expand=True if beside else None, tight=not beside, spacing=0, scroll=ft.ScrollMode.AUTO if beside else None,
                      horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
                ft.Container(padding=ft.Padding.only(bottom=Space.LG), content=ft.Text(
                    entry.title, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.section_title))),
                *facts]),
            ft.Column(tight=True, spacing=Space.SM, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=buttons)]))


def model_card(shell, entry: LibraryEntry, poster: PosterSpace | None = None) -> ft.Control:
    palette = palette_for(shell.page)
    run = shell.page.run_task

    def manage(_e) -> None:
        run(shell.edit_model, entry)

    def activate(_e) -> None:
        run(shell.open_model, entry.path)

    # The folder of a copy is the library's own and says nothing to the user.
    place = entry.folder_name if entry.storage == LINKED else source_label(entry.storage)
    if poster:
        cover = _cover(shell, entry, poster)
        if poster.details:
            content: ft.Control = ft.Row(spacing=0, vertical_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
                cover, _details(shell, entry, poster.details, manage, activate)])
        else:
            below = ([_details(shell, entry, 0, manage, activate)] if poster.facts
                     else [_caption(shell, entry, place, manage), *([_action(shell, entry, manage, activate)] if poster.action else [])])
            content = ft.Column(spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[cover, *below])
        return ft.Container(
            key=f"model:{entry.id}", expand=True, bgcolor=palette.card, border=ft.Border.all(1, palette.outline_variant),
            border_radius=Radius.CARD, clip_behavior=ft.ClipBehavior.ANTI_ALIAS, ink=True, tooltip=_tooltip(entry),
            on_click=manage if entry.missing else activate, content=content)
    return ft.Container(
        key=f"model:{entry.id}",
        bgcolor=palette.card,
        border=ft.Border.all(1, palette.outline_variant),
        border_radius=Radius.CARD,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        ink=True,
        tooltip=_tooltip(entry),
        on_click=manage if entry.missing else activate,
        content=ft.Column(spacing=0, controls=[
            _cover(shell, entry),
            ft.Container(padding=ft.Padding.only(left=Space.MD, right=Space.XS, top=Space.SM), content=ft.Column(
                spacing=0, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
                    # The title has the whole width: two cards share a row of 320 px.
                    ft.Text(entry.title, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                            style=text_style(TYPE.card_title, color=palette.on_surface_variant if entry.missing else palette.on_surface)),
                    ft.Row(spacing=Space.XS, controls=[
                        ft.Icon(_SOURCE_ICONS[entry.storage], size=Size.ICON_SM, color=palette.on_surface_variant,
                                semantics_label=source_label(entry.storage)),
                        ft.Text(f"{kind_label(entry.kind)} · {_tags(entry) or place}", expand=True, max_lines=1,
                                style=text_style(TYPE.meta, color=palette.on_surface_variant),
                                overflow=ft.TextOverflow.ELLIPSIS),
                        ft.IconButton(key=f"edit:{entry.id}", icon=ft.Icon(AppIcon.EDIT, size=Size.ICON, semantics_label=tr(
                            "Edit name and tags", "编辑名称与标签", "名前とタグを編集")), padding=0,
                                      width=Size.ROW_DESKTOP, height=Size.ROW_DESKTOP,
                                      tooltip=tr("Edit name and tags", "编辑名称与标签", "名前とタグを編集"), on_click=manage),
                    ]),
                ])),
        ]),
    )
