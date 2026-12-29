"""Pick a second actor without closing the stage or exposing the private copy's filename."""
from __future__ import annotations

import asyncio

import flet as ft

from ...i18n import tr
from ...presentation.library_view import Query, apply, kind_label
from ..icons import AppIcon
from ..services import pictures
from ..services.dialogs import component_content, dismiss_dialog
from ..stores.app_state import use_shell
from ..theme import text_style
from ..tokens import TYPE, Size, Space
from .form import note
from .model_card import source_label


@ft.component
def _Picker(choose):
    shell = use_shell()
    library, _ = ft.use_state(shell.library.state)
    search, set_search = ft.use_state("")
    limit, more = ft.use_state(60)
    entries = apply((e for e in library.entries if not e.missing), Query(text=search, sort="recent"))

    def row(entry):
        thumbnail = shell.library.thumbnails.cached(entry)
        picture = (ft.Image(src=pictures.source(thumbnail), fit=ft.BoxFit.CONTAIN, width=Size.ROW_DESKTOP, height=Size.ROW_DESKTOP)
                   if thumbnail else ft.Icon(AppIcon.MODEL))
        detail = f"{kind_label(entry.kind)} · {source_label(entry.storage)}"
        return ft.ListTile(key=f"include:{entry.id}", leading=picture,
                           title=ft.Text(entry.title, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label)),
                           subtitle=ft.Text(detail, max_lines=1), on_click=lambda _: choose(entry))

    items = [row(entry) for entry in entries[:limit]]
    if len(entries) > limit:
        items.append(ft.TextButton(tr("Show more", "显示更多", "さらに表示"), on_click=lambda _: more(limit + 60)))
    elif not entries:
        items.append(note(shell, tr("No available model", "没有可用的模型", "利用できるモデルがありません")))
    return ft.Column(width=Size.DIALOG_MAX_WIDTH, height=shell.state.layout.form_height(460), spacing=Space.SM, controls=[
        ft.TextField(key="actor-search", value=search, prefix_icon=AppIcon.SEARCH, dense=True,
                     hint_text=tr("Search names or tags", "搜索名称或标签", "名前・タグを検索"),
                     on_change=lambda e: set_search(e.control.value or "")),
        ft.ListView(expand=True, spacing=0, controls=items)])


async def pick_actor(shell):
    result = asyncio.get_running_loop().create_future()

    def choose(entry):
        if not result.done():
            result.set_result(entry)
            dismiss_dialog(shell.page, dialog)

    dialog = ft.AlertDialog(
        title=ft.Text(tr("Add from library", "从资源库添加角色", "ライブラリから追加")),
        content=component_content(_Picker, choose),
        actions=[ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _: choose(None))],
        on_dismiss=lambda _: result.done() or result.set_result(None))
    shell.page.show_dialog(dialog)
    return await result
