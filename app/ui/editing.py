"""What the editor's buttons and shortcuts do: they ask, call the store and tell the result."""
from __future__ import annotations

import asyncio
import logging
import tempfile
from datetime import datetime
from pathlib import Path

import flet as ft

from ..config import app_config
from ..core import android_model, motion_files, motion_table
from ..core.animation_render import SourceFileError, safe_name
from ..core.models import LIVE2D
from ..i18n import tr
from ..presentation import playback, shortcuts
from ..presentation.viewport import STEP
from . import routes
from .atlas_editing import AtlasEditing
from .components.camera_dialog import show_camera
from .components.dope_sheet import show_dope_sheet
from .components.export_dialog import show_export
from .components.form import note
from .components.guides import show_guides
from .components.motion_dialog import show_import, show_markers, show_timing
from .components.motion_table import show_input
from .components.pose_library import show_poses
from .components.range_dialog import show_range
from .look_editing import LookEditing
from .services import pickers, transfer
from .services.dialogs import confirm, dismiss_dialog, prompt_text, prompt_time
from .stores.editor import READY
from .stores.jobs import REFUSED, free_path
from .stores.tasks import MOTION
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
        if await self.leave() and self.shell.select(routes.EDITOR):
            await self.store.open(path)

    async def pick(self) -> None:
        if path := await pickers.pick_source(tr("Edit a model, project or package", "打开要编辑的模型、工程或资源包",
                                                "編集するモデル・プロジェクト・パッケージ")):
            await self.open(path)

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
        if record is not None and await self.leave() and self.shell.select(routes.EDITOR):
            if await self.store.restore(record):
                self.shell.notify("success", tr("Recovered a copy", "已恢复为副本", "コピーを復元しました"),
                                  tr("Save it to keep it.", "请另存以长期保留。", "残すには保存してください。"))

    # ── saving ───────────────────────────────────────────────────────────────

    async def save(self) -> bool:
        store = self.store
        if store.doc is None or store.state.busy:
            return False
        folder = await pickers.pick_target(tr("Save the edited copy in", "将编辑后的副本保存到", "編集済みコピーの保存先"))
        if not folder:
            return False
        try:
            target = await store.save_copy(Path(folder))
        except REFUSED as exc:
            self.failed(tr("Could not save", "保存失败", "保存できませんでした"), exc)
            return False
        await self.shell.saved(tr("Saved a copy", "已保存副本", "コピーを保存しました"), target)
        return True

    async def export_model(self) -> None:
        """The model alone, without the editor's data."""
        store = self.store
        folder = await pickers.pick_target(tr("Export the model to", "将模型导出到", "モデルの書き出し先"))
        if not folder:
            return
        target = free_path(Path(folder), safe_name(store.state.name))
        try:
            await store.run(tr("Exporting the model", "正在导出模型", "モデルを書き出し中"),
                            lambda _progress, _cancelled: store.doc.export_model(target))
        except REFUSED as exc:
            self.failed(tr("Export failed", "导出失败", "書き出しに失敗しました"), exc)
            return
        await self.shell.saved(tr("Model exported", "模型已导出", "モデルを書き出しました"), target)

    @staticmethod
    def android_title() -> str:
        return tr("Android wallpaper model ZIP", "Android 壁纸模型 ZIP", "Android 壁紙モデル ZIP")

    async def wallpaper(self) -> None:
        """Open the native player without changing the editor or creating a document."""
        try:
            await transfer.wallpaper()
        except REFUSED as exc:
            self.failed(tr("Could not open live wallpaper", "无法打开动态壁纸", "ライブ壁紙を開けません"), exc)

    async def export_android(self, preview: bool = False) -> None:
        """Prepare the current animation for local playback by FletAnim on Android."""
        store = self.store
        doc, name = store.doc, store.state.animation
        if doc is None or store.state.busy:
            return
        title = self.android_title()
        source = Path(store.state.path)

        async def write(target: Path):
            await store.run(title, lambda _progress, cancelled: android_model.write(
                doc.session, doc.export_model, name, target, source=source, cancelled=cancelled))

        try:
            if preview:
                with tempfile.TemporaryDirectory() as folder:
                    target = Path(folder) / "model.zip"
                    await write(target)
                    opened = await transfer.wallpaper(target)
                if (opened and self.shell.state.placing and store.doc is doc
                        and self.shell.state.destination == routes.EDITOR):
                    self.shell.enter(routes.DESKTOP)
                return
            target = await self.shell._export_file(title, safe_name(f"{store.state.name}-{name or 'model'}-android"), ".zip")
            if target is None or store.doc is not doc or name != store.state.animation:
                return
            await write(target)
        except SourceFileError:
            self.shell._source_warning()
            return
        except InterruptedError:
            return
        except REFUSED as exc:
            self.failed(tr("Cannot prepare this model for Android", "无法制作 Android 模型包", "Android 用に書き出せません"), exc)
            return
        self.shell._remember_folder(target)
        await self.shell.saved(tr("Import this ZIP in FletAnim for Android", "请在 Android 的 FletAnim 中导入此 ZIP",
                                  "Android の FletAnim にこの ZIP を読み込んでください"), target)

    def export_pose(self) -> None:
        self._show_export(still=True)

    def export_animation(self) -> None:
        self._show_export(still=False)

    def _show_export(self, *, still: bool) -> None:
        store = self.store
        if store.player is None or store.state.phase != READY or store.state.busy:
            return
        live = store.state.kind == LIVE2D
        if not still and not store.duration:
            return
        store.pause()
        doc = store.doc
        name = safe_name(f"{store.state.name} {store.state.animation}")

        async def preview(options, keep_view, *, on_frame=None):
            if store.doc is not doc or store.state.phase != READY:
                raise InterruptedError
            return await doc.export_animation(None, options, keep_view=keep_view, progress=lambda _part: None,
                                              cancelled=lambda: store.doc is not doc, on_frame=on_frame)

        async def save(options, keep_view: bool) -> None:
            async def write(target):
                if store.doc is not doc or store.state.phase != READY:
                    return None  # the model was closed while the file picker was open
                return await store.export_animation(target, options, keep_view=keep_view)

            await self.shell.write_animation(f"{name} {options.start:.3f}s" if still else name, options, write)

        if still:
            show_export(self.shell, store.player, save, start=store.time, still=True, pose_values=tuple(doc.displayed_pose().items()) if live else (),
                        on_preview=preview)
        else:
            start, end = playback.clip(store.state.play_range, store.duration)
            show_export(self.shell, store.player, save, start=start, end=end, speed=store.state.speed,
                        manual_count=len(doc.active_values()) if live else 0, playhead=store.time, duration=store.duration,
                        on_preview=preview, sound=self.shell.audio.source(store, store.state.animation))

    # ── animations ───────────────────────────────────────────────────────────

    async def jump_time(self) -> None:
        store = self.store
        if not store.duration or store.state.busy:
            return
        store.pause()
        doc, animation = store.doc, store.state.animation
        seconds = await prompt_time(self.page, store.time, store.duration)
        if seconds is not None and store.doc is doc and store.state.animation == animation:
            store.locate(seconds)

    async def import_motion(self) -> None:
        doc = self.store.doc
        if doc is None or self.store.state.busy:
            return
        self.store.pause()
        title = tr("Import motions", "导入动作", "モーションの読み込み")
        files = await pickers.pick_files(title, ["json", "csv", "tsv"])
        if not files or self.store.doc is not doc:
            return
        try:
            if any(Path(p).suffix.lower() in (".csv", ".tsv") for p in files):
                if len(files) != 1:
                    raise ValueError(tr("Choose one performance table at a time.", "表演数据表请逐个导入。", "表は 1 つずつ読み込んでください。"))
                table = await self.store.run(title, lambda _progress, _stop: motion_table.Table.read(Path(files[0])))
                if self.store.doc is doc:
                    show_input(self.shell, table)
                return
            clips = await self.store.run(title, lambda _progress, _cancelled: tuple(
                clip for path in files for clip in motion_files.read(Path(path))))
        except REFUSED as exc:
            self.failed(title, exc)
            return
        if self.store.doc is doc:
            show_import(self.shell, clips)

    async def export_json(self, title, name, data) -> None:
        doc = self.store.doc
        if doc is None or self.store.state.busy:
            return
        target = await self.shell._export_file(title, safe_name(name), ".json")
        if target is None or self.store.doc is not doc:
            return
        try:
            original = Path(self.store.state.path)
            await self.store.run(title, lambda _progress, _cancelled: motion_files.write_json(doc.session, target, data, source=original))
        except SourceFileError:
            self.shell._source_warning()
            return
        except REFUSED as exc:
            self.failed(title, exc)
            return
        self.shell._remember_folder(target)
        await self.shell.saved(tr("JSON exported", "已导出 JSON", "JSON を書き出しました"), target)

    async def export_motion(self) -> None:
        store = self.store
        name = store.state.animation
        if store.doc is None or not name:
            return
        title = tr("Export motion data", "导出动作数据", "モーションデータの書き出し")
        try:
            data = motion_files.payload(store.doc.session, name)
        except REFUSED as exc:
            self.failed(title, exc)
            return
        await self.export_json(title, name + (".motion3" if store.state.kind == LIVE2D else ".animation"), data)

    async def rename_animation(self) -> None:
        store = self.store
        doc, source = store.doc, store.state.animation
        if doc is None or not source:
            return
        live = store.state.kind == LIVE2D
        title = tr("Move this motion to a new group", "将此动作移到新组", "モーションを新しいグループへ移動") if live else tr(
            "Rename animation", "重命名动作", "モーションの名前を変更")
        label = tr("New group", "新组名", "グループ名") if live else tr("Name", "名称", "名前")
        name = await prompt_text(self.page, title, label, value=source.split("[")[0] if live else source,
                                 confirm_label=tr("Apply", "应用", "適用"))
        if name and store.doc is doc and source == store.state.animation and source != name.strip():
            try:
                store.rename_animation(name.strip())
            except REFUSED as exc:
                store.refused(str(exc))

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

    def on_key(self, pressed: str) -> None:
        shell, store = self.shell, self.store
        if store.state.phase != READY or store.state.busy:
            return
        action = shortcuts.find(pressed, app_config.get("shortcuts"))
        if not action or (shell.typing and action != "save"):
            return
        if store.state.recording and action == "clear_selection":
            store.recorder.toggle()
            return
        if store.recorder.take and action != "record":
            return
        run = self.page.run_task
        common = {
            "record": store.recorder.toggle,
            "pose_library": lambda: show_poses(shell),
            "onion": lambda: setattr(store.guides, "onion", not store.guides.onion) if store.duration else None,
            "undo": store.undo, "redo": store.redo, "play": store.toggle_play, "add_key": store.add_key,
            "previous_frame": lambda: store.step_frame(-1), "next_frame": lambda: store.step_frame(1),
            "previous_key": lambda: store.step_key(-1), "next_key": lambda: store.step_key(1),
            "camera": lambda: show_camera(shell), "camera_key": store.camera.capture,
            "guides": lambda: show_guides(shell, store, editor=True),
            "pin_reference": lambda: run(store.guides.pin, store), "show_reference": lambda: store.guides.toggle(store),
            "jump_time": lambda: run(self.jump_time),
            "edit_range": lambda: show_range(store),
            "mark_in": lambda: store.mark_range(True), "mark_out": lambda: store.mark_range(False), "clear_range": store.clear_range,
            "delete_key": store.delete_key, "save": lambda: run(self.save), "export_animation": self.export_animation,
            "new_animation": lambda: run(self.new_animation), "copy_animation": lambda: run(self.copy_animation),
            "save_selection": lambda: run(self.name_selection),
            "zoom_in": lambda: store.zoom(STEP), "zoom_out": lambda: store.zoom(1 / STEP), "zoom_fit": store.fit,
            "zoom_focus": store.focus_selection, "export_selection": self.export_selection,
        }
        editing = {
            "key_overview": lambda: show_dope_sheet(shell),
            "event_list": lambda: show_markers(shell), "motion_settings": lambda: show_timing(shell),
            "next_event": lambda: store.step_marker(1), "previous_event": lambda: store.step_marker(-1),
            "import_motion": lambda: run(self.import_motion),
            "copy_keys": store.keys.copy, "cut_keys": lambda: store.keys.copy(cut=True), "paste_keys": store.keys.paste,
            "nudge_left": lambda: store.keys.nudge(-1), "nudge_right": lambda: store.keys.nudge(1), "snap": store.toggle_grid,
        }
        if action in editing and store.state.task == MOTION:
            editing[action]()
        elif action in common:
            common[action]()
        elif action not in shortcuts.PREVIEW:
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
        dismiss_dialog(page)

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
        dismiss_dialog(page)

    title.on_submit = seconds.on_submit = done
    page.show_dialog(ft.AlertDialog(
        modal=True, title=ft.Text(tr("New animation", "新建动画", "新しいアニメーション")),
        content=ft.Container(width=Size.DIALOG_MAX_WIDTH, content=ft.Row(controls=[title, seconds])),
        actions=[ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: dismiss_dialog(page)),
                 ft.FilledButton(tr("Create", "新建", "作成"), on_click=done)],
        on_dismiss=lambda _e: answer.done() or answer.set_result(None)))
    return await answer


async def _pick_record(shell, records: list[dict]) -> dict | None:
    page = shell.page
    answer: asyncio.Future = asyncio.get_running_loop().create_future()

    def done(record: dict | None) -> None:
        if not answer.done():
            answer.set_result(record)
        dismiss_dialog(page)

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
