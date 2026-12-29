"""The page of the server and browser editions: a browser tab instead of a window."""
from __future__ import annotations

import asyncio
from contextvars import Context, copy_context

import flet as ft

from ..core.results import sweep
from .app import mount
from .shell import Shell


async def open_page(page: ft.Page) -> Shell:
    await asyncio.to_thread(sweep)
    page.title = "Fuwamado"
    page.padding = 0
    shell = mount(page, size=(page.width or 1280, page.height or 800))

    async def closed(_event) -> None:
        await shell.release()

    page.on_close = closed
    await shell.start()
    return shell


class Sessions:
    """A server can shut down with tabs still connected, or waiting to reconnect."""

    def __init__(self):
        self.active: dict[Shell, Context] = {}

    async def open(self, page: ft.Page) -> None:
        shell = await open_page(page)
        # The server lifespan callback has no Flet page, but unmounting the
        # renderer and closing an edited document both need the tab's context.
        self.active[shell] = copy_context()

        async def closed(_event):
            await self._end(shell)

        page.on_close = closed

    async def _end(self, shell: Shell) -> None:
        if self.active.pop(shell, None) is None:
            return
        players = [player for player in (shell.viewer.player, shell.editor.player) if player is not None]
        try:
            # Removing a Flet control stops its render loop. The view can outlive
            # the socket for reconnection, so only unmount it on final shutdown.
            shell.page.controls = []
            shell.page.update()
            await asyncio.gather(*(player.wait_closed() for player in players))
        finally:
            await shell.release()

    async def close(self):
        await asyncio.gather(*(asyncio.create_task(self._end(shell), context=context)
                               for shell, context in tuple(self.active.items())))
