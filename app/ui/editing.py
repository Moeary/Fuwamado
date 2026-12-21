"""What the editor's buttons and shortcuts do: they ask, call the store and tell the result."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path

import flet as ft

from ..config import app_config
from ..core.animation_render import safe_name
from ..core.models import LIVE2D
from ..i18n import tr
from ..presentation import playback, shortcuts
from ..presentation.viewport import STEP
from . import routes
from .atlas_editing import AtlasEditing
from .components.export_dialog import show_export
from .components.form import note
from .look_editing import LookEditing
from .services import pickers
from .services.dialogs import confirm, dialog_open, prompt_text
from .stores.editor import READY
from .stores.jobs import REFUSED, free_path
from .theme import text_style
from .tokens import TYPE, Size, Space

_log = logging.getLogger(__name__)
NEW_SECONDS = 2.0


class Editing:
    def __init__(self, shell):
        self.shell = shell
        self.look = LookEditing(self)
        self.atlas = AtlasEditing(self)

    @property
    def store(self):
        return self.shell.editor

    @property
    def page(self) -> ft.Page:
        return self.shell.page

    def failed(self, title: str, exc: Exception) -> None:
        self.shell.failed(title, exc)

    # ── opening ──────────────────────────────────────────────────────────────

    async def leave(self) -> bool:
        """Ask about unsaved changes; False keeps the model open."""
        store = self.store
        if store.doc is None or not store.state.dirty:
            return True
        answer = await _ask_unsaved(self.page, store.state.name)
        if answer == "save":
            return await self.save()
        return answer == "discard"

    async def open(self, path: str | Path) -> None:
        if await self.leave():
            self.shell.select(routes.EDITOR)
            await self.store.open(path)

    async def pick(self) -> None:
        paths = await pickers.pick_files(tr("Edit a model, project or package", "打开要编辑的模型、工程或资源包",
                                            "編集するモデル・プロジェクト・パッケージ"), multiple=False)
        if paths:
            await self.open(paths[0])

    async def pick_folder(self) -> None:
        if folder := await pickers.pick_folder(tr("Edit a model folder", "打开要编辑的模型文件夹", "編集するモデルフォルダー")):
            await self.open(folder)

    async def close_model(self) -> None:
        if await self.leave():
            await self.store.close_model()

    async def recover(self) -> None:
        records = await self.store.recovery_points()
        if not records:
            self.shell.notify("info", tr("No recovery points", "没有恢复点", "復元ポイントはありません"),
                              tr("One is written regularly while a model has unsaved changes.",
                                 "模型有未保存的修改时会定期写入恢复点。", "未保存の変更がある間、定期的に作成されます。"))
            return
        record = await _pick_record(self.shell, records)
        if record is not None and await self.leave():
            self.shell.select(routes.EDITOR)
            if await self.store.restore(record):
                self.shell.notify("success", tr("Recovered a copy", "已恢复为副本", "コピーを復元しました"),
                                  tr("Save it to keep it.", "请另存以长期保留。", "残すには保存してください。"))

    # ── saving ───────────────────────────────────────────────────────────────

    async def save(self) -> bool:
        store = self.store
        if store.doc is None or store.state.busy:
            return False
        folder = await pickers.pick_folder(tr("Save the edited copy in", "将编辑后的副本保存到", "編集済みコピーの保存先"))
        if not folder:
            return False
        try:
            target = await store.save_copy(Path(folder))
        except REFUSED as exc:
            self.failed(tr("Could not save", "保存失败", "保存できませんでした"), exc)
            return False
        self.shell.notify("success", tr("Saved a copy", "已保存副本", "コピーを保存しました"), str(target))
        return True

    async def export_model(self) -> None:
        """The model alone, without the editor's data."""
        store = self.store
        folder = await pickers.pick_folder(tr("Export the model to", "将模型导出到", "モデルの書き出し先"))
        if not folder:
            return
        target = free_path(Path(folder), safe_name(store.state.name))
        try:
            await store.run(tr("Exporting the model", "正在导出模型", "モデルを書き出し中"),
                            lambda _progress, _cancelled: store.doc.export_model(target))
        except REFUSED as exc:
            self.failed(tr("Export failed", "导出失败", "書き出しに失敗しました"), exc)
            return
        self.shell.notify("success", tr("Model exported", "模型已导出", "モデルを書き出しました"), str(target))

    def export_animation(self) -> None:
        store = self.store
        if store.player is None or store.state.phase != READY or not store.duration or store.state.busy:
            return
        store.pause()
        start, end = playback.clip(store.state.play_range, store.duration)
        show_export(self.shell, store.player, self._export_animation, start=start, end=end, speed=store.state.speed)

    async def _export_animation(self, options, keep_view: bool) -> None:
        store = self.store
        name = safe_name(f"{store.state.name} {store.state.animation}")
        await self.shell.write_animation(
            name, options, lambda target: store.export_animation(target, options, keep_view=keep_view))

    # ── animations ───────────────────────────────────────────────────────────

    async def new_animation(self) -> None:
        store = self.store
        if store.doc is None:
            return
        answer = await _ask_animation(self.shell, _free_name(store.doc.animations(), "New"))
        if answer:
            store.create_animation(*answer)

    async def copy_animation(self) -> None:
        store = self.store
        if store.doc is None or not store.state.animation:
            return
        base = safe_name(store.state.animation.replace("[", "_").replace("]", ""))
        name = await prompt_text(self.page, tr("Copy the animation", "复制动画", "アニメーションを複製"),
                                 tr("Name", "名称", "名前"), confirm_label=tr("Copy", "复制", "複製"),
                                 value=_free_name(store.doc.animations(), f"{base}_copy"))
        if name and name.strip():
            store.clone_animation(name.strip())

    async def delete_animation(self) -> None:
        store = self.store
        name = store.state.animation
        if name and await confirm(self.page, tr("Delete the animation?", "删除此动画？", "アニメーションを削除しますか？"), name,
                                  informative=tr("Undo brings it back.", "可以撤销。", "元に戻せます。"),
                                  confirm_label=tr("Delete", "删除", "削除"), danger=True):
            store.delete_animation()

    # ── named selections (Live2D) ────────────────────────────────────────────

    async def name_selection(self) -> None:
        store = self.store
        doc = store.doc
        if doc is None or store.state.kind != LIVE2D or not doc.state.selection:
            return
        name = await prompt_text(self.page, tr("Save the selection", "保存选区", "選択を保存"),
                                 tr("Name", "名称", "名前"), confirm_label=tr("Save", "保存", "保存"))
        if name and name.strip():
            store.edit(doc.session.save_named_selection, name.strip(), doc.state.selection)

    async def rename_selection(self, previous: str) -> None:
        name = await prompt_text(self.page, tr("Rename the selection", "重命名选区", "選択の名前を変更"),
                                 tr("Name", "名称", "名前"), confirm_label=tr("Rename", "重命名", "変更"), value=previous)
        if name and name.strip() and name.strip() != previous:
            self.store.edit(self.store.doc.session.rename_named_selection, previous, name.strip())

    def export_selection(self) -> None:
        store = self.store
        if store.state.kind == LIVE2D and store.doc.state.selection and not store.state.busy:
            self.look.export_psd(selected=True)

    # ── the keyboard ─────────────────────────────────────────────────────────

    def on_key(self, event: ft.KeyboardEvent) -> None:
        shell, store = self.shell, self.store
        if shell.key_catcher is not None:
            shell.key_catcher(shortcuts.spell(event.key, shift=event.shift, ctrl=event.ctrl, alt=event.alt, meta=event.meta))
            return
        if shell.state.destination != routes.EDITOR or store.state.phase != READY or dialog_open(self.page):
            return
        pressed = shortcuts.spell(event.key, shift=event.shift, ctrl=event.ctrl, alt=event.alt, meta=event.meta)
        action = shortcuts.find(pressed, app_config.get("shortcuts"))
        if not action or (shell.typing and action != "save"):
            return
        run = self.page.run_task
        common = {
            "undo": store.undo, "redo": store.redo, "play": store.toggle_play, "add_key": store.add_key,
            "delete_key": store.delete_key, "save": lambda: run(self.save), "export_animation": self.export_animation,
            "new_animation": lambda: run(self.new_animation), "copy_animation": lambda: run(self.copy_animation),
            "save_selection": lambda: run(self.name_selection),
            "zoom_in": lambda: store.zoom(STEP), "zoom_out": lambda: store.zoom(1 / STEP), "zoom_fit": store.fit,
            "export_selection": self.export_selection,
        }
        if action in common:
            common[action]()
        else:
            store.doc.shortcut(action)


def _free_name(taken, base: str) -> str:
    name, number = base, 1
    while name in taken:
        number += 1
        name = f"{base}{number}"
    return name


async def _ask_unsaved(page: ft.Page, name: str) -> str:
    """"save", "discard" or empty."""
    answer: asyncio.Future[str] = asyncio.get_running_loop().create_future()

    def done(value: str) -> None:
        if not answer.done():
            answer.set_result(value)
        page.pop_dialog()

    page.show_dialog(ft.AlertDialog(
        modal=True, title=ft.Text(tr("Unsaved changes", "有未保存的修改", "未保存の変更があります")),
        content=ft.Container(width=Size.DIALOG_MAX_WIDTH, content=ft.Text(
            tr(f"{name} was changed. Save a copy before going on?", f"「{name}」已修改，是否先保存副本？",
               f"「{name}」は変更されています。コピーを保存しますか？"), style=text_style(TYPE.body))),
        actions=[ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: done("")),
                 ft.TextButton(tr("Discard", "放弃修改", "破棄"), on_click=lambda _e: done("discard")),
                 ft.FilledButton(tr("Save…", "保存…", "保存…"), on_click=lambda _e: done("save"))],
        on_dismiss=lambda _e: answer.done() or answer.set_result("")))
    return await answer


async def _ask_animation(shell, name: str) -> tuple[str, float] | None:
    page = shell.page
    answer: asyncio.Future = asyncio.get_running_loop().create_future()
    title = ft.TextField(label=tr("Name", "名称", "名前"), value=name, autofocus=True, expand=True)
    seconds = ft.TextField(label=tr("Seconds", "时长（秒）", "長さ（秒）"), value=f"{NEW_SECONDS:g}", width=120)

    def done(_event=None) -> None:
        try:
            length = float(seconds.value)
            if length <= 0 or not (title.value or "").strip():
                raise ValueError
        except ValueError:
            seconds.error = tr("Above 0", "须大于 0", "0 より大きく")
            seconds.update()
            return
        if not answer.done():
            answer.set_result((title.value.strip(), length))
        page.pop_dialog()

    title.on_submit = seconds.on_submit = done
    page.show_dialog(ft.AlertDialog(
        modal=True, title=ft.Text(tr("New animation", "新建动画", "新しいアニメーション")),
        content=ft.Container(width=Size.DIALOG_MAX_WIDTH, content=ft.Row(controls=[title, seconds])),
        actions=[ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: page.pop_dialog()),
                 ft.FilledButton(tr("Create", "新建", "作成"), on_click=done)],
        on_dismiss=lambda _e: answer.done() or answer.set_result(None)))
    return await answer


async def _pick_record(shell, records: list[dict]) -> dict | None:
    page = shell.page
    answer: asyncio.Future = asyncio.get_running_loop().create_future()

    def done(record: dict | None) -> None:
        if not answer.done():
            answer.set_result(record)
        page.pop_dialog()

    def row(record: dict) -> ft.Control:
        made = datetime.fromisoformat(record["created"]).astimezone()
        kind = "Live2D" if record["kind"] == LIVE2D else "Spine"
        return ft.ListTile(title=Path(record["source"]).name, subtitle=f"{made:%Y-%m-%d %H:%M:%S} · {kind}",
                           tooltip=record["source"], on_click=lambda _e: done(record))

    page.show_dialog(ft.AlertDialog(
        modal=True, title=ft.Text(tr("Recover", "恢复工程", "復元")),
        content=ft.Container(width=Size.DIALOG_MAX_WIDTH, height=360, content=ft.Column(spacing=Space.SM, controls=[
            note(shell, tr("Opens a copy. The original files are not touched.", "以副本打开，不会覆盖原文件。",
                           "コピーを開きます。元のファイルは変更されません。")),
            ft.ListView(expand=True, controls=[row(r) for r in records])])),
        actions=[ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: done(None))],
        on_dismiss=lambda _e: answer.done() or answer.set_result(None)))
    return await answer
