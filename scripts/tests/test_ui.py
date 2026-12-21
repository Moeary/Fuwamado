"""Render every page without a client: Flet builds and serializes the controls as for a window."""
import asyncio
import dataclasses
import gc
import unittest

from isolation import isolate

isolate()

import flet as ft
import msgpack
from flet.controls.base_control import BaseControl
from flet.controls.context import _context_page
from flet.messaging.connection import Connection
from flet.messaging.protocol import configure_encode_object_for_msgpack
from flet.messaging.session import Session
from flet.pubsub.pubsub_hub import PubSubHub

from app.core.models import LibraryEntry
from app.core.runtimes import RuntimeStatus
from app.i18n import tr
from app.ui import routes
from app.ui.app import App
from app.ui.shell import Shell
from app.ui.stores.app_state import register_shell
from app.ui.stores.viewer import FAILED, READY


class Client(Connection):
    def __init__(self):
        super().__init__()
        self.loop = asyncio.get_running_loop()
        self.pubsubhub = PubSubHub(self.loop)
        self.errors = []

    def send_message(self, message):
        self.encode([message.action, message.body])

    def encode(self, value):
        return msgpack.packb(value, default=configure_encode_object_for_msgpack(BaseControl))

    def dispose(self):
        pass


def walk(control, seen=None):
    """Every control below ``control``, through rendered components."""
    seen = set() if seen is None else seen
    if isinstance(control, (list, tuple)):
        for item in control:
            yield from walk(item, seen)
    elif isinstance(control, BaseControl) and id(control) not in seen:
        seen.add(id(control))
        yield control
        for name in {"_b", *(f.name for f in dataclasses.fields(control))} - {"_parent", "page", "data"}:
            value = getattr(control, name, None)
            if isinstance(value, (BaseControl, list, tuple)):
                yield from walk(value, seen)


class PagesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        client = Client()
        self.session = Session(client)
        client.encode(self.session.get_page_patch())
        self.page = self.session.page
        _context_page.set(self.page)  # as inside an app callback
        self.shell = Shell(self.page)
        register_shell(self.shell)
        self.page.render(App, self.shell)
        await asyncio.sleep(0.05)

    async def texts(self):
        await asyncio.sleep(0.1)
        return {c.value for c in walk(self.page.views[0]) if isinstance(c, ft.Text) and c.value}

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
