"""Edit the catalog entry without renaming a file, and manage its source."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import flet as ft

from ... import edition
from ...core.models import LibraryEntry
from ...i18n import tr
from ...presentation.library_view import kind_label
from ..icons import AppIcon
from ..services.dialogs import dismiss_dialog
from ..theme import text_style
from ..tokens import TYPE, Size, Space
from .form import note
from .model_card import LINKED, MISSING, source_label


def tags_from(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(tag for item in re.split(r"[,，、\n]", text) if (tag := item.strip().lstrip("#").strip())))


async def edit_details(shell, entry: LibraryEntry) -> None:
    answer = asyncio.get_running_loop().create_future()
    folder = next((r for r in shell.library.state.roots if r.id == entry.folder_id), None)
    path = Path(entry.path)
    original = str(path.relative_to(folder.path)) if folder and path.is_relative_to(folder.path) else path.name
    alias = ft.TextField(key="library-alias", label=tr("Display name", "显示名称", "表示名"),
                         value=entry.alias, hint_text=entry.name, max_length=120, dense=True)
    tags = ft.TextField(key="library-tags", label=tr("Tags, separated by commas", "标签，用逗号分隔", "タグ（カンマ区切り）"),
                        value=", ".join(entry.tags), hint_text=tr("Work, casual", "工作，日常", "仕事、普段"), dense=True)

    def done(action):
        if answer.done():
            return
        parts = tags_from(tags.value or "")
        if action != "cancel" and (len(parts) > 16 or any(len(tag) > 40 for tag in parts)):
            tags.error = tr("Use up to 16 tags of 40 characters each.", "最多 16 个标签，每个不超过 40 字。", "各40文字、16タグまでです。")
            tags.update()
            return
        answer.set_result((action, (alias.value or "").strip(), parts))
        dismiss_dialog(shell.page, dialog)

    played = tr(f"Played {entry.opens} times", f"播放 {entry.opens} 次", f"再生 {entry.opens} 回")
    actions = []
    if entry.storage == LINKED and not edition.remote():
        actions.append(ft.TextButton(tr("Save & relink…", "保存并重新定位…", "保存して再指定…"), icon=AppIcon.LINKED,
                                     on_click=lambda _: done("relink")))
        if not entry.missing:
            actions.append(ft.TextButton(tr("Save & copy to library", "保存并复制入库", "保存してコピー"), icon=AppIcon.COPY_FILES,
                                         on_click=lambda _: done("copy")))
    if not entry.missing and not edition.remote():
        actions.append(ft.TextButton(tr("Show file", "显示文件", "ファイルを表示"), icon=AppIcon.FOLDER,
                                     on_click=lambda _: shell.page.run_task(shell.reveal, entry.path)))
    info = [kind_label(entry.kind), source_label(entry.storage), played]
    if entry.missing:
        info.append(source_label(MISSING))
    body = [
        note(shell, "  ·  ".join(info)),
        ft.Text(original if edition.remote() or entry.storage != LINKED else entry.path, selectable=True, style=text_style(TYPE.body)),
        alias, tags,
        note(shell, tr("Only the library changes. The file keeps its original name.",
                       "只修改资源库资料，原文件名保持不变。", "ライブラリ内の表示だけが変わります。元のファイル名は変わりません。")),
    ]
    if actions:
        body.append(ft.Row(wrap=True, spacing=Space.XS, run_spacing=Space.XS, controls=actions))
    dialog = ft.AlertDialog(
        title=ft.Text(entry.name, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, style=text_style(TYPE.section_title_compact)),
        scrollable=True,
        content=ft.Column(width=Size.DIALOG_MAX_WIDTH, tight=True, spacing=Space.MD,
                          horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=body),
        actions=[ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _: done("cancel")),
                 ft.FilledButton(tr("Save", "保存", "保存"), key="library-save", on_click=lambda _: done("save"))],
        on_dismiss=lambda _: answer.done() or answer.set_result(("cancel", "", ())))
    shell.page.show_dialog(dialog)
    action, name, parts = await answer
    if action != "cancel" and (name, parts) != (entry.alias, entry.tags):
        await shell.library.annotate(entry, name, parts)
    if action == "relink":
        await shell.relink_folder(entry.folder_id)
    elif action == "copy":
        await shell.library.copy_models(entry.path)
