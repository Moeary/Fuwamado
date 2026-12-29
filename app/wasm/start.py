"""The browser edition's entry point: main.py calls ``run`` when Python itself runs in a browser."""
from __future__ import annotations

import asyncio
import importlib
import logging
import sys
import zipfile
from pathlib import Path

import flet as ft

from .. import bootstrap, edition
from ..i18n import tr
from ..ui.remote import open_page
from ..ui.services.transfer import Links
from . import engine, jobs, live2d, storage

_log = logging.getLogger(__name__)

LATER = "packages/opencv_python.zip"  # OpenCV: only PSD work needs it, and it is a third of the download


async def _load_later() -> None:
    import flet_js
    from pyodide.http import pyfetch

    base = str(flet_js.documentUrl).split("#")[0].split("?")[0].rsplit("/", 1)[0]
    try:
        response = await pyfetch(f"{base}/{LATER}")
        if not response.ok:
            raise OSError(f"HTTP {response.status}")
        archive, target = Path("/tmp/later.zip"), Path("/lib/later")
        archive.write_bytes(await response.bytes())
        with zipfile.ZipFile(archive) as package:
            package.extractall(target)
        archive.unlink()
        sys.path.append(str(target))
        importlib.invalidate_caches()
    except OSError as exc:
        _log.warning("OpenCV could not be loaded, PSD work will fail: %s", exc)


async def _start_live2d() -> None:
    """Before the first model asks; one that cannot start is reported there again."""
    if live2d.ready():
        try:
            await live2d.start_core()
        except Exception as exc:
            _log.warning("Cubism Core did not start: %s", exc)


async def _main(page: ft.Page) -> None:
    await storage.open_data()
    bootstrap.prepare()
    folders = storage.Folders()
    Links.open_ticket, Links.close_ticket = folders.open_ticket, folders.close_ticket
    page.run_task(_start_live2d)
    shell = await open_page(page)
    if edition.android():
        from .android import bind_back

        unbind = bind_back(shell)

        async def closed(_event):
            unbind()
            await shell.release()

        page.on_close = closed
    print("Fuwamado is ready", flush=True)  # in the browser's console: scripts/tools/web_smoke.py waits for it
    if not storage.owner:
        shell.notify("warning", tr("Nothing is saved in this tab", "此标签页的内容不会保存", "このタブの内容は保存されません"),
                     tr("Fuwamado is open in another tab, or the browser allows no storage.",
                        "Fuwamado 已在另一个标签页打开，或浏览器不允许存储。",
                        "Fuwamado が別のタブで開かれているか、ブラウザーが保存を許可していません。"), long=True)
    storage.keep_saving(page, shell.library, lambda exc: shell.notify(
        "error", tr("Could not save to the browser", "无法写入浏览器存储", "ブラウザーに保存できません"), str(exc)))
    await asyncio.sleep(1)
    await _load_later()


def run() -> None:
    engine.install()
    jobs.install()
    ft.run(_main)
