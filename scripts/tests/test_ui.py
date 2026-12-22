"""Render every page without a client."""
import asyncio
import gc
import unittest
from pathlib import Path

from isolation import isolate

isolate()

import flet as ft
from pages import SIZES, PageCase, place, walk

from app.config import app_config
from app.core.models import IMAGE, LibraryEntry
from app.core.runtimes import RuntimeStatus
from app.core.sources import Item
from app.i18n import tr
from app.presentation import shortcuts
from app.ui import routes
from app.ui.components.shortcut_list import labels
from app.ui.layout import LayoutState
from app.ui.stores.viewer import EMPTY, FAILED, LOADING, READY


class PagesTest(PageCase):
    async def test_library_states(self):
        library = self.shell.library.state
        library.loaded = True
        self.assertIn(tr("No models yet", "还没有模型", ""), await self.texts())
        library.folders = ("/models",)
        self.shell.state.runtimes = RuntimeStatus(("4.2",), False, "live2d_license_required", "")
        library.entries = (LibraryEntry(1, "/models/a/hero.json", "spine", "spine-json", "hero", 1, 1, 1.0),
                           LibraryEntry(2, "/models/b/koi.model3.json", "live2d", "model3", "koi", 1, 1, 1.0))
        texts = await self.texts()
        self.assertTrue({"hero", "koi"} <= texts, texts)

    async def test_viewer_and_settings(self):
        self.shell.select(routes.VIEWER)
        self.assertIn(tr("Nothing open", "尚未打开模型", ""), await self.texts())
        viewer = self.shell.viewer.state
        viewer.name, viewer.error, viewer.phase = "hero", "no atlas", FAILED
        self.assertIn("no atlas", await self.texts())
        self.shell.state.runtimes = RuntimeStatus(("4.2",), False, "live2d_license_required", "")
        self.shell.select(routes.SETTINGS)
        self.shell.state.settings_section = "programs"
        self.assertIn("Live2D Cubism 3–5", await self.texts())

    async def test_every_window_size(self):
        """Every page is drawn at every size, and the stage keeps its place: a player that moved would start again."""
        shell, stages = self.shell, set()
        shell.library.state.loaded, shell.library.state.folders = True, ("/models",)
        shell.library.state.entries = (LibraryEntry(1, "/models/a/hero.json", "spine", "spine-json", "hero", 1, 1, 1.0),)
        for size in SIZES:
            shell.state.layout = LayoutState(*size)
            for destination in routes.DESTINATIONS:
                shell.viewer.state.phase = EMPTY
                shell.select(destination)
                self.assertIn(routes.label(routes.SETTINGS), await self.texts(), (size, destination))
            shell.select(routes.VIEWER)
            shell.viewer.state.name, shell.viewer.state.phase = "hero", LOADING
            for immersive in (True, False):
                shell.state.immersive = immersive
                self.assertIn("hero", await self.texts(), size)
                stages.add(place(self.page.views[0], lambda c: isinstance(c, ft.GestureDetector) and c.on_size_change is not None))
        self.assertEqual(len(stages), 1, stages)
        self.assertNotIn(None, stages)

    async def test_settings(self):
        shell = self.shell
        shell.select(routes.SETTINGS)
        for section, text in (("general", tr("Text size", "文字大小", "")), ("general", tr("Folder for results", "输出目录", "")),
                              ("assistant", tr("Folder for results", "输出工作区", "")),
                              ("programs", "FFmpeg"), ("about", tr("Data folder", "数据文件夹", ""))):
            shell.state.settings_section = section
            self.assertIn(text, await self.texts(), section)
        shell.set_output_root("/results")
        self.assertEqual((Path(shell.extract.state.output), Path(shell.tools.psd.state.output)), (Path("/results/extracted"), Path("/results/psd")))
        shell.set_output_root("")

    async def test_recording_a_shortcut(self):
        shell = self.shell
        self.assertEqual({a for actions in labels().values() for a in actions}, set(shortcuts.DEFAULTS))
        shell.select(routes.SETTINGS)
        shell.state.settings_section = "editor"
        await self.texts()
        field = next(c for c in walk(self.page.views[0]) if isinstance(c, ft.Container) and c.on_click and getattr(c.content, "value", "") == "Space")
        field.on_click(None)
        await self.texts()

        def press(key):
            shell.on_key(ft.KeyboardEvent(name="keyboard_event", control=self.page, key=key, shift=False, ctrl=False, alt=False, meta=False))

        press("Shift Left")
        self.assertIsNotNone(shell.key_catcher)
        press("P")
        self.assertIn("P", await self.texts())
        self.assertIsNone(shell.key_catcher)
        self.assertEqual(app_config.get("shortcuts"), {"play": "P"})
        shell.set_setting("shortcuts", {})

    async def test_player_keeps_its_page_across_renders(self):
        store = self.shell.viewer
        store.player = player = ft.Image("x.png")
        store.state.name, store.state.phase = "hero", READY
        self.shell.select(routes.VIEWER)
        for fps in (1, 2, 3):
            await asyncio.sleep(0.05)
            store.state.name = f"hero {fps}"
            await asyncio.sleep(0.05)
            gc.collect()
            self.assertIs(player.page, self.page)
        store.player = None

    async def test_only_the_model(self):
        """The panels are hidden, so the player stays where it is and does not start again."""
        shell, store = self.shell, self.shell.viewer
        store.player = player = ft.Image("x.png")
        store.state.name, store.state.path, store.state.phase = "hero", "/m/hero.json", READY
        shell.select(routes.VIEWER)
        await self.texts()

        def visible():
            return {c.value for c in walk(self.page.views[0]) if isinstance(c, ft.Text) and shown(c)}

        def shown(control):
            while isinstance(control, ft.Control):
                if not control.visible:
                    return False
                control = control.parent
            return True

        self.assertIn("hero", visible())
        key = {"name": "keyboard_event", "control": self.page, "shift": False, "ctrl": False, "alt": False, "meta": False}
        shell.on_key(ft.KeyboardEvent(key="F", **key))
        await self.texts()
        self.assertTrue(shell.state.immersive)
        self.assertNotIn("hero", visible())
        self.assertIs(player.page, self.page)
        shell.on_key(ft.KeyboardEvent(key="Escape", **key))
        self.assertFalse(shell.state.immersive)
        store.player = None

    async def test_going_through_a_source(self):
        shell, state = self.shell, self.shell.viewer.state
        pictures = tuple(Item(Path(f"/m/{n}.png"), n, IMAGE) for n in "abc")
        first, _, last = (str(item.path) for item in pictures)
        state.items, state.path, state.origin = pictures, first, first
        await shell.viewing.step(-1)
        self.assertEqual((state.origin, state.kind), (last, IMAGE))
        await shell.viewing.step(1)
        self.assertEqual(state.origin, first)

    async def test_missing_model_reports_instead_of_raising(self):
        await self.shell.open_model("/nowhere/hero.model3.json")
        self.assertEqual(self.shell.viewer.state.phase, FAILED)
        self.assertTrue(self.shell.viewer.state.error)


if __name__ == "__main__":
    unittest.main()
