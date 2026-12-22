"""The page of the server and browser editions: a browser tab instead of a window."""
from __future__ import annotations

import asyncio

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


async def page_session(page: ft.Page) -> None:
    await open_page(page)
