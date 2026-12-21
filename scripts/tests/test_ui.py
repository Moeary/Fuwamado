"""Render every page without a client."""
import asyncio
import gc
import unittest

from isolation import isolate

isolate()

import flet as ft
from pages import PageCase

from app.core.models import LibraryEntry
from app.core.runtimes import RuntimeStatus
from app.i18n import tr
from app.ui import routes
from app.ui.stores.viewer import FAILED, READY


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
        self.assertIn("Live2D Cubism 3–5", await self.texts())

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

    async def test_missing_model_reports_instead_of_raising(self):
        await self.shell.open_model("/nowhere/hero.model3.json")
        self.assertEqual(self.shell.viewer.state.phase, FAILED)
        self.assertTrue(self.shell.viewer.state.error)


if __name__ == "__main__":
    unittest.main()
