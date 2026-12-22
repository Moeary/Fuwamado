"""A page without a client: Flet builds and serializes the controls as for a window."""
import asyncio
import dataclasses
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

from app.ui.app import App
from app.ui.shell import Shell
from app.ui.stores.app_state import register_shell

SIZES = ((390, 844), (844, 390), (768, 1024), (720, 520), (1280, 800), (1920, 1080))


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


class PageCase(unittest.IsolatedAsyncioTestCase):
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


def place(root, wanted, path=()):
    """Where ``wanted(control)`` stands in the page, as the client sees it: types and positions."""
    if isinstance(root, (list, tuple)):
        found = (place(item, wanted, (*path, i)) for i, item in enumerate(root))
        return next((f for f in found if f), None)
    if not isinstance(root, BaseControl):
        return None
    path = (*path, type(root).__name__)
    if wanted(root):
        return path
    for name in ("_b", *(f.name for f in dataclasses.fields(root))):
        if name not in ("_parent", "_i", "page", "data") and isinstance(value := getattr(root, name, None), (BaseControl, list, tuple)):
            if found := place(value, wanted, (*path, name)):
                return found
    return None
