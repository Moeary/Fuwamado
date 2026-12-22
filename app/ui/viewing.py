"""What the preview's buttons and keys do, and going between looking at a model and changing it."""
from __future__ import annotations

import logging
import shutil
import uuid
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from ..bootstrap import temp_dir
from ..config import app_config
from ..core.models import IMAGE, SPINE
from ..i18n import tr
from ..presentation import shortcuts
from ..presentation.viewport import STEP
from . import routes
from .services.dialogs import prompt_text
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
        carried = Carried(self._motion_shown(), viewer.view, (viewer.player.state.get("skin") or "") if state.kind == SPINE and viewer.player else "")
        if editor.doc is None or editor.state.path != state.origin:
            await shell.editing.open(state.origin)
            if editor.doc is None or editor.state.path != state.origin:
                return  # the user kept the other model, or it cannot be edited
        else:
            shell.select(routes.EDITOR)
        if state.phase == READY:
            editor.adopt(*carried)

    def _motion_shown(self) -> str:
        state = self.store.state
        return state.actions[state.action].key if state.action is not None and state.action < len(state.actions) else ""

    async def look(self) -> None:
        """The editor's model in the preview, as it is now, with its motion and view."""
        shell, viewer, editor = self.shell, self.shell.viewer, self.shell.editor
        shell.select(routes.VIEWER)
        if editor.doc is None or editor.state.phase != editor_store.READY:
            return
        editor.pause()
        path, name, carried = editor.state.path, editor.state.name, Carried(
            editor.state.animation, editor.view, editor.doc.state.skin if editor.state.kind == SPINE else "")
        edits = editor.edit_state()
        same = viewer.state.phase == READY and viewer.state.origin == path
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

    async def save_scheme(self) -> None:
        store = self.store
        taken = {s.name for s in store.state.schemes}
        number = len(taken) + 1
        while (name := tr(f"Look {number}", f"方案 {number}", f"プリセット {number}")) in taken:
            number += 1
        name = await prompt_text(self.shell.page, tr("Save the parameters", "保存参数方案", "パラメータを保存"), tr("Name", "名称", "名前"),
                                 confirm_label=tr("Save", "保存", "保存"), value=name)
        if name and name.strip() and store.player is not None:
            self.shell.try_now(tr("Could not save", "保存失败", "保存できませんでした"), store.save_scheme, name.strip())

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
            "zoom_in": lambda: store.zoom(STEP), "zoom_out": lambda: store.zoom(1 / STEP), "zoom_fit": store.fit,
        }
        if action := known.get(shortcuts.find(pressed, app_config.get("shortcuts"))):
            action()


__all__ = ["Neighbour", "Viewing"]
