"""What the preview's buttons and keys do, and going between looking at a model and changing it."""
from __future__ import annotations

import logging
import shutil
import uuid
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

import flet as ft

from .. import edition
from ..bootstrap import temp_dir
from ..config import app_config
from ..core.models import IMAGE, LIVE2D, SPINE
from ..i18n import tr
from ..presentation import shortcuts
from ..presentation.viewport import STEP
from . import routes
from .components.event_log import show_history
from .components.export_dialog import show_viewer_export
from .components.guides import show_guides
from .components.range_dialog import show_range
from .services.dialogs import dismiss_dialog, prompt_text, prompt_time
from .stores import editor as editor_store
from .stores.jobs import REFUSED
from .stores.tools import CONVERT
from .stores.viewer import FAILED, READY, Carried

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Neighbour:
    """Something the preview can go on to: a model of the library, or another thing in the opened source."""

    path: str
    name: str
    entry: object = None  # LibraryEntry
    item: object = None  # core.sources.Item


class Viewing:
    def __init__(self, shell):
        self.shell = shell
        self._copy: Path | None = None  # the edited model being shown
        self._shown = None  # the editor's state it was made from
        self._slots = {}  # slots in the preview may be renumbered after deleting a motion
        self._slot_owner = None

    @property
    def store(self):
        return self.shell.viewer

    # ── looking and changing ─────────────────────────────────────────────────

    async def edit(self) -> None:
        """The same model in the editor, with its motion and view."""
        shell, viewer, editor = self.shell, self.shell.viewer, self.shell.editor
        state = viewer.state
        if not state.path or state.kind == IMAGE:
            shell.select(routes.EDITOR)
            return
        carried = Carried(self._motion_shown(), viewer.view,
                          viewer.current_look() if state.kind == SPINE and viewer.player else "",
                          viewer.live_playback(), viewer.spine_playback())
        if editor.doc is None or editor.state.path != state.origin:
            await shell.editing.open(state.origin)
            if editor.doc is None or editor.state.path != state.origin:
                return  # the user kept the other model, or it cannot be edited
        elif not shell.select(routes.EDITOR):
            return
        if state.phase == READY:
            if carried.live:
                self._slots = editor.doc.preview_keys(edited=state.edited)
                self._slot_owner = (editor._identity, state.player)
                carried = carried._replace(motion=self._slots.get(carried.motion, ""))
            editor.adopt(carried.motion, carried.view, carried.skin, carried.live, carried.spine)

    def _motion_shown(self) -> str:
        state = self.store.state
        return state.actions[state.action].key if state.action is not None and state.action < len(state.actions) else ""

    async def wallpaper(self) -> None:
        """Use the same editable Spine copy and selected motion as the Android export."""
        shell, origin = self.shell, self.store.state.origin
        if not edition.android_wallpaper() or self.store.state.kind != SPINE or not origin:
            return
        await self.edit()
        if (shell.state.destination == routes.EDITOR and shell.editor.state.path == origin
                and shell.editor.doc is not None and shell.editor.state.kind == SPINE):
            await shell.editing.export_android(True)

    async def look(self) -> None:
        """The editor's model in the preview, as it is now, with its motion and view."""
        shell, viewer, editor = self.shell, self.shell.viewer, self.shell.editor
        if not shell.select(routes.VIEWER):
            return
        if editor.doc is None or editor.state.phase != editor_store.READY:
            return
        live = editor.doc.preview_state() if editor.state.kind == LIVE2D else None
        spine = editor.doc.preview_state() if editor.state.kind == SPINE else None
        editor.pause()
        edits = editor.edit_state()
        motion = editor.state.animation
        if live:
            keys = editor.doc.preview_keys(edited=edits is not None)
            live = replace(live, color_tracks=tuple((k, c) for k, name in keys.items() if (c := editor.doc.color_tracks(name))))
            motion = next((key for key, value in keys.items() if value == motion), "")
        path, name, carried = editor.state.path, editor.state.name, Carried(
            motion, editor.camera.baseline, editor.doc.state.skin if spine else "", live, spine,
            cameras=editor.camera.catalog(edited=edits is not None))
        same = viewer.state.phase == READY and viewer.state.origin == path
        if same:
            order = [viewer.state.actions[i].key for i in viewer.state.playlist if i < len(viewer.state.actions)]
            clicks = viewer.reactions.profile
            if live and self._slot_owner == (editor._identity, viewer.state.player):
                remapped = {value: key for key, value in keys.items()}
                mapping = {key: remapped[name] for key, name in self._slots.items() if name in remapped}
                clicks = clicks.remap(mapping)
                order = [mapping[key] for key in order if key in mapping]
            carried = carried._replace(queue=(viewer.state.play_mode, tuple(order)), clicks=clicks)
        if same and (self._shown == edits if viewer.state.edited else edits is None):
            viewer.adopt(*carried)
        elif edits is not None:
            await self._show_edited(path, name, edits, carried)
        elif viewer.state.origin == path:
            await viewer.open(path, name, carried=carried)
        else:
            await viewer.open_source(path, carried=carried)

    async def _show_edited(self, path: str, name: str, edits, carried) -> None:
        shell, viewer, editor = self.shell, self.shell.viewer, self.shell.editor
        doc, old, dress = editor.doc, self._copy, partial(editor.doc.dress, look=edits[1])
        target = temp_dir() / f"stage-{uuid.uuid4().hex}"
        target.parent.mkdir(parents=True, exist_ok=True)
        viewer.leave_source(path, name)
        try:
            model = await editor.run(tr("Preparing the preview", "正在准备预览", "プレビューを準備中"),
                                     lambda _progress, _cancelled: doc.export_model(target))
        except REFUSED as exc:
            _log.warning("Could not show the edited model: %s", exc)
            viewer.state.error, viewer.state.phase = str(exc) or type(exc).__name__, FAILED
            return
        if viewer.state.origin != path or shell.state.destination not in routes.STAGE:
            shutil.rmtree(target, ignore_errors=True)  # something else was opened meanwhile
            return
        self._copy, self._shown = target, edits
        await viewer.open(model, name, edited_from=path, dress=dress, carried=carried)
        if old is not None:
            shutil.rmtree(old, ignore_errors=True)

    # ── going through the models ─────────────────────────────────────────────

    def neighbours(self) -> tuple[Neighbour, ...]:
        items = self.store.state.items
        if len(items) > 1:
            return tuple(Neighbour(str(i.path), i.name, item=i) for i in items)
        return tuple(Neighbour(e.path, e.name, entry=e) for e in self.shell.library.visible())

    def place(self, neighbours: tuple[Neighbour, ...]) -> int | None:
        origin = self.store.state.origin
        return next((n for n, other in enumerate(neighbours) if other.path == origin), None)

    async def go(self, neighbour: Neighbour) -> None:
        if neighbour.item is not None:
            await self.store.show(neighbour.item)
        else:
            await self.shell.open_model(neighbour.path)

    async def step(self, offset: int) -> None:
        """The next or previous model; from one that is not among them, the first."""
        neighbours = self.neighbours()
        place = self.place(neighbours)
        if neighbours and (len(neighbours) > 1 or place is None):
            await self.go(neighbours[0 if place is None else (place + offset) % len(neighbours)])

    def toggle_filmstrip(self) -> None:
        self.shell.set_setting("filmstrip", not app_config.get("filmstrip"))

    # ── other actions ────────────────────────────────────────────────────────

    def set_immersive(self, on: bool) -> None:
        self.shell.state.immersive = on and bool(self.store.state.path)

    async def convert(self) -> None:
        """Another Spine version of this model."""
        shell = self.shell
        shell.show_tool(CONVERT)
        await shell.attempt(tr("Could not read the files", "无法读取文件", "ファイルを読み取れません"),
                            shell.tools.convert.add([self.store.state.path]))

    def parameter(self, identifier: str) -> None:
        """Click the name for precise input or to release just this slider."""
        store, page = self.store, self.shell.page
        player = store.player
        if player is None or store.panels is None:
            return
        low, high, _ = player.info["parameters"][identifier]
        value = store.held.get(identifier, store.panels.parameters.value(identifier))
        field = ft.TextField(autofocus=True, value=f"{value:g}", label=tr("Value", "数值", "値"),
                             helper=f"{low:g} … {high:g}")

        def apply(_event, release=False) -> None:
            if player is not store.player:
                dismiss_dialog(page)
                return
            number = None
            if not release:
                try:
                    number = float(field.value or "")
                    if not low <= number <= high:
                        raise ValueError
                except ValueError:
                    field.error = tr(f"Use a value from {low:g} to {high:g}", f"请输入 {low:g} 至 {high:g} 之间的数值",
                                     f"{low:g}～{high:g} の範囲で入力してください")
                    field.update()
                    return
            dismiss_dialog(page)
            store.change_parameter(identifier, number)

        field.on_submit = apply
        page.show_dialog(ft.AlertDialog(
            modal=True, scrollable=True, title=ft.Text(identifier), content=field, actions=[
                ft.TextButton(tr("Cancel", "取消", "キャンセル"), on_click=lambda _e: dismiss_dialog(page)),
                ft.TextButton(tr("Follow motion", "跟随动作", "モーションに戻す"), disabled=identifier not in store.held,
                              on_click=lambda e: apply(e, True)),
                ft.FilledButton(tr("Pin value", "固定数值", "値を固定"), on_click=apply)]))

    async def save_scheme(self) -> None:
        store = self.store
        taken = {s.name for s in store.state.schemes}
        number = len(taken) + 1
        while (name := tr(f"Look {number}", f"方案 {number}", f"プリセット {number}")) in taken:
            number += 1
        name = await prompt_text(self.shell.page, tr("Save the look", "保存当前方案", "現在の設定を保存"), tr("Name", "名称", "名前"),
                                 confirm_label=tr("Save", "保存", "保存"), value=name)
        if name and name.strip() and store.player is not None:
            self.shell.try_now(tr("Could not save", "保存失败", "保存できませんでした"), store.save_scheme, name.strip())

    async def jump_time(self) -> None:
        store = self.store
        if not store.seekable:
            return
        player, action = store.player, store.state.action
        paused = player.paused
        player.pause()
        store.state.paused = True
        seconds = await prompt_time(self.shell.page, self.store.playhead, player.duration)
        if player is not store.player or action != store.state.action:
            return
        if seconds is not None:
            store.locate(seconds)
        elif not paused:
            player.resume()
            store.state.paused = False

    # ── the keyboard ─────────────────────────────────────────────────────────

    def on_key(self, pressed: str) -> None:
        shell, store = self.shell, self.store
        if pressed == "Escape" and shell.state.immersive:
            self.set_immersive(False)
            return
        if shell.typing:
            return
        run = shell.page.run_task
        known = {
            "next_model": lambda: run(self.step, 1), "previous_model": lambda: run(self.step, -1),
            "immersive": lambda: self.set_immersive(not shell.state.immersive), "play": store.toggle_play,
            "previous_frame": lambda: store.step_frame(-1), "next_frame": lambda: store.step_frame(1),
            "camera": lambda: store.set_camera(not store.state.camera_active),
            "guides": lambda: show_guides(shell, store, editor=False),
            "pin_reference": lambda: run(store.guides.pin, store), "show_reference": lambda: store.guides.toggle(store),
            "jump_time": lambda: run(self.jump_time), "event_list": lambda: show_history(shell),
            "next_action": lambda: store.advance_action(1), "previous_action": lambda: store.advance_action(-1),
            "edit_range": lambda: show_range(store), "export_animation": lambda: show_viewer_export(shell),
            "mark_in": lambda: store.mark_range(True), "mark_out": lambda: store.mark_range(False), "clear_range": store.clear_range,
            "zoom_in": lambda: store.zoom(STEP), "zoom_out": lambda: store.zoom(1 / STEP), "zoom_fit": store.fit,
        }
        if action := known.get(shortcuts.find(pressed, app_config.get("shortcuts"))):
            action()


__all__ = ["Neighbour", "Viewing"]
