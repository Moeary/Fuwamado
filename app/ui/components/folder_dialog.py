"""Choosing a folder where the browser is: sent from the user's computer, or one the server shares."""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import flet as ft

from ... import edition
from ...core.animation_render import safe_name
from ...core.sources import unpack
from ...i18n import tr
from ...paths import received_dir
from ..icons import AppIcon
from ..services import transfer
from ..services.dialogs import component_content, dismiss_dialog
from ..stores.app_state import use_shell
from ..stores.jobs import free_path
from ..theme import palette_for, text_style
from ..tokens import TYPE, Radius, Size, Space
from .form import note

LIST_HEIGHT = 260


def shared_roots() -> tuple[Path, ...]:
    """The folders of the server its owner opened with ``--root``."""
    return transfer.Links.roots if edition.current() == edition.SERVER else ()


def subfolders(folder: Path, roots: tuple[Path, ...]) -> list[Path]:
    """Visible folders in ``folder``; one that leads out of the shared folders is left out."""
    try:
        found = [p for p in folder.iterdir() if p.is_dir() and not p.name.startswith(".")]
    except OSError:
        return []
    return sorted((p for p in found if any(p.resolve().is_relative_to(r) for r in roots)), key=lambda p: p.name.casefold())


@ft.component
def _FolderForm(ticket: transfer.FolderTicket, on_files, on_shared):
    shell = use_shell()
    roots = shared_roots()
    here, set_here = ft.use_state(None)
    palette = palette_for(shell.page)
    parts: list[ft.Control] = [
        note(shell, tr("The files are copied to this browser's storage. Your folder is not changed.", "文件会复制到本浏览器的存储中，原文件夹不会改动。",
                       "ファイルはこのブラウザーの保存領域にコピーされます。元のフォルダーは変更されません。") if edition.in_browser() else
             tr("The files are uploaded to the server. Your folder is not changed.", "文件会上传到服务器，原文件夹不会改动。",
                "ファイルはサーバーにアップロードされます。元のフォルダーは変更されません。")),
        ft.Row(wrap=True, controls=[
            ft.FilledButton(tr("Choose a folder…", "选择文件夹…", "フォルダーを選択…"), icon=AppIcon.FOLDER,
                            url=ft.Url(ticket.address, target=ft.UrlTarget.BLANK)),
            ft.OutlinedButton(tr("ZIP or single files…", "选择 ZIP 或多个文件…", "ZIP または個別のファイル…"), icon=AppIcon.OPEN_FILE,
                              on_click=lambda _e: on_files())])]
    if roots:
        rows = [ft.Container(
            key=str(p), height=Size.ROW_DESKTOP, border_radius=Radius.CONTROL, ink=True, padding=ft.Padding.symmetric(horizontal=Space.MD),
            on_click=lambda _e, p=p: set_here(p), content=ft.Row(controls=[
                ft.Icon(AppIcon.FOLDER, size=Size.ICON_SM),
                ft.Text(str(p) if here is None else p.name, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.body))]))
            for p in (roots if here is None else subfolders(here, roots))]
        up = None if here is None or here in roots else here.parent
        parts += [
            ft.Divider(height=Space.LG),
            ft.Row(controls=[
                ft.IconButton(icon=AppIcon.UP, tooltip=tr("Up", "上一级", "上へ"), disabled=here is None, on_click=lambda _e: set_here(up)),
                ft.Text(tr("On the server", "服务器上的文件夹", "サーバー上のフォルダー") if here is None else str(here), expand=True, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.label, color=palette.on_surface_variant)),
                ft.FilledTonalButton(tr("Use this one", "使用此文件夹", "このフォルダーを使う"), disabled=here is None, on_click=lambda _e: on_shared(here))]),
            ft.Container(height=LIST_HEIGHT, content=ft.ListView(spacing=Space.XXS, controls=rows))]
    parts.append(ft.Row(alignment=ft.MainAxisAlignment.END, controls=[
        ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: shell.dismiss_dialog())]))
    return ft.Column(tight=True, width=Size.DIALOG_MAX_WIDTH, spacing=Space.MD, controls=parts)


def settle(folder: Path, keep: bool) -> Path:
    """Unpack sent ZIPs, and give a folder that stays a place and a name of its own."""
    files = [p for p in folder.iterdir() if not p.name.startswith(".")]
    for archive in [p for p in files if p.suffix.lower() == ".zip"]:
        unpack(archive, folder if len(files) == 1 else folder / archive.stem)
        archive.unlink()
    entries = [p for p in folder.iterdir() if not p.name.startswith((".", "__MACOSX"))]
    content = entries[0] if len(entries) == 1 and entries[0].is_dir() else folder
    if not keep:
        return content
    name = content.name if content != folder else min((p.name.split(".")[0] for p in entries), key=len, default="models")
    received_dir().mkdir(parents=True, exist_ok=True)
    target = free_path(received_dir(), safe_name(name))
    shutil.move(content, target)
    return target


async def ask_folder(title: str, *, keep: bool) -> Path | None:
    page = ft.context.page
    folder = transfer.incoming()
    if edition.android():
        # WebView cannot transfer a directory from a separate browser tab.
        # The Android document picker accepts a ZIP or multiple loose files.
        if await transfer.receive(title, None, True, folder):
            return await asyncio.to_thread(settle, folder, keep)
        shutil.rmtree(folder, ignore_errors=True)
        return None
    ticket = transfer.FolderTicket(folder)
    answer: asyncio.Future = asyncio.get_running_loop().create_future()

    def give(value) -> None:
        if not answer.done():
            answer.set_result(value)
            dismiss_dialog(page)

    ticket.arrived.add_done_callback(lambda f: f.cancelled() or give("sent" if f.result() else None))
    page.show_dialog(ft.AlertDialog(
        title=ft.Text(title), on_dismiss=lambda _e: answer.done() or answer.set_result(None),
        content=component_content(_FolderForm, ticket, lambda: give("files"), give)))
    try:
        chosen = await answer
    finally:
        ticket.close()
    if isinstance(chosen, Path):
        return chosen
    if chosen == "files" and not await transfer.receive(title, None, True, folder):
        chosen = None
    if chosen is None:
        shutil.rmtree(folder, ignore_errors=True)
        return None
    return await asyncio.to_thread(settle, folder, keep)
