"""The library: every model of the added folders, filtered and sorted."""
from __future__ import annotations

import flet as ft

from ... import edition
from ...core.models import LIVE2D, SPINE
from ...i18n import tr
from ...presentation import library_view
from ..components.model_card import ASPECT, model_card
from ..components.page_frame import message, page_frame
from ..icons import AppIcon, StateIcon
from ..stores.app_state import use_shell
from ..theme import palette_for, text_style
from ..tokens import TYPE, Size, Space


def _filters(shell) -> ft.Control:
    store = shell.library
    query = store.state.query
    return ft.Row(wrap=True, spacing=Space.SM, run_spacing=Space.SM, controls=[
        ft.TextField(
            value=query.text, width=Size.SEARCH_FIELD, dense=True, prefix_icon=AppIcon.SEARCH,
            hint_text=tr("Search names and folders", "搜索名称或文件夹", "名前・フォルダーを検索"),
            on_change=lambda e: store.filter(text=e.control.value or ""),
        ),
        ft.SegmentedButton(
            selected=[query.kind], show_selected_icon=False,
            segments=[ft.Segment(value=k, label=library_view.kind_label(k)) for k in (library_view.ALL, LIVE2D, SPINE)],
            on_change=lambda e: store.filter(kind=next(iter(e.control.selected), library_view.ALL)),
        ),
        ft.IconButton(
            icon=StateIcon.FAVORITE.pick(query.favorites), selected=query.favorites,
            tooltip=tr("Favorites only", "只看收藏", "お気に入りのみ"),
            on_click=lambda _e: store.filter(favorites=not query.favorites),
        ),
        ft.PopupMenuButton(
            icon=AppIcon.SORT, tooltip=tr("Sort", "排序", "並べ替え"),
            items=[ft.PopupMenuItem(content=library_view.sort_label(s), checked=s == query.sort,
                                    on_click=lambda _e, s=s: store.filter(sort=s)) for s in library_view.SORTS],
        ),
    ])


def _open_actions(shell) -> list[ft.Control]:
    run = shell.page.run_task
    return [
        ft.OutlinedButton(tr("Open file", "打开文件", "ファイルを開く"), icon=AppIcon.OPEN_FILE,
                          on_click=lambda _e: run(shell.pick_model)),
        ft.FilledButton(tr("Add folder", "添加文件夹", "フォルダーを追加"), icon=AppIcon.ADD_FOLDER,
                        on_click=lambda _e: run(shell.pick_folder)),
    ]


@ft.component
def LibraryPage():
    shell = use_shell()
    store = shell.library
    state, _ = ft.use_state(store.state)
    title = tr("Library", "资源库", "ライブラリ")
    if not state.loaded:
        return page_frame(shell, title, ft.Container())
    if not state.folders:
        return page_frame(shell, title, message(
            shell, AppIcon.MODEL, tr("No models yet", "还没有模型", "モデルがありません"),
            tr("Add a folder with Spine models, or open a single one. Files are copied to this browser's storage.",
               "添加存放 Spine 模型的文件夹，或直接打开单个模型。文件会复制到本浏览器的存储中。",
               "Spine のモデルがあるフォルダーを追加するか、モデルを開いてください。ファイルはこのブラウザーに保存されます。") if edition.in_browser() else
            tr("Add a folder with Live2D or Spine models, or open a single one. Your files are uploaded, or read from the server's shared folders.",
               "添加存放 Live2D 或 Spine 模型的文件夹，或直接打开单个模型。文件会上传到服务器，也可使用服务器上的共享文件夹。",
               "Live2D や Spine のモデルがあるフォルダーを追加するか、モデルを開いてください。ファイルはアップロードされます。") if edition.remote() else
            tr("Add a folder with Live2D or Spine models, or open a single file. Files stay where they are.",
               "添加存放 Live2D 或 Spine 模型的文件夹，或直接打开单个文件。文件会留在原处。",
               "Live2D や Spine のモデルがあるフォルダーを追加するか、ファイルを開いてください。ファイルは移動しません。"),
            actions=_open_actions(shell)))

    found = store.visible()
    shown = found[:state.shown]
    palette = palette_for(shell.page)
    if shown:
        body: ft.Control = ft.GridView(
            expand=True, max_extent=Size.CARD, child_aspect_ratio=ASPECT, spacing=Space.MD, run_spacing=Space.MD,
            padding=ft.Padding.only(bottom=Space.XL), controls=[model_card(shell, e) for e in shown])
        if len(found) > len(shown):
            more = tr(f"Show more ({len(found) - len(shown)})", f"显示更多（{len(found) - len(shown)}）",
                      f"さらに表示（{len(found) - len(shown)}）")
            body = ft.Column(expand=True, controls=[body, ft.Row(alignment=ft.MainAxisAlignment.CENTER, controls=[
                ft.TextButton(more, on_click=lambda _e: store.show_more())])])
    elif state.scanning:
        body = ft.Container()
    else:
        body = message(shell, AppIcon.SEARCH, tr("Nothing found", "没有匹配的模型", "見つかりません"))
    status = ft.Text(
        tr(f"Scanning {state.scanning}", f"正在扫描 {state.scanning}", f"スキャン中 {state.scanning}") if state.scanning
        else tr(f"{len(found)} model(s)", f"{len(found)} 个模型", f"{len(found)} 件"),
        style=text_style(TYPE.meta, color=palette.on_surface_variant), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
    below = ft.Column(tight=True, spacing=Space.SM, controls=[
        _filters(shell), status, ft.ProgressBar(visible=bool(state.scanning))])
    rescan = ft.IconButton(icon=AppIcon.RESCAN, disabled=bool(state.scanning),
                           tooltip=tr("Scan the folders again", "重新扫描", "再スキャン"),
                           on_click=lambda _e: shell.page.run_task(store.rescan))
    return page_frame(shell, title, body, actions=[rescan, *_open_actions(shell)], below=below)
