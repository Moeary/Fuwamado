"""Further windows of a packaged app are drawn by the app itself.

flet-desktop would look for Flet's own client, which a build does not have, and
download it.  A built app that is started with an address shows that page
instead of running its Python part, just as Flet's client does.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import uuid
from pathlib import Path

import flet_anim as anim

from ...paths import is_packaged


def command(url: str, pid_file: str, executable: str | None = None) -> list[str]:
    # Launch the runner itself, including on macOS. Launch Services can lose the
    # hidden-window flag and leave a child unconnected even after it wrote its PID.
    return [executable or sys.executable, url, pid_file]


async def _open(page_url: str, assets_dir: str | None, hidden: bool, **_options):
    pid_file = str(Path(tempfile.gettempdir()) / f"fuwamado-{uuid.uuid4().hex}")
    env = {**os.environ, **({"FLET_HIDE_WINDOW_ON_START": "true"} if hidden else {})}
    process = await asyncio.create_subprocess_exec(*command(page_url, pid_file), env=env)
    return process, pid_file


def use(*, packaged: bool) -> None:
    if packaged:
        import flet_desktop

        flet_desktop.open_flet_view_async = _open
    if sys.platform in ("linux", "darwin"):
        from . import wallpaper

        wallpaper.use(packaged=packaged)


def _quit_gtk() -> bool:
    # The Linux runner returns from g_application_run() on application quit.
    # Destroying the implicit Flutter view first can race GTK's raster thread.
    # Queue the native call directly on GTK's main context, outside Python.
    import ctypes as c

    try:
        native = c.CDLL(None)
        current = native.g_application_get_default
        current.argtypes, current.restype = [], c.c_void_p
        queue = native.g_idle_add_once
        queue.argtypes, queue.restype = [c.c_void_p, c.c_void_p], c.c_uint
        app = current()
        return bool(app and queue(native.g_application_quit, app))
    except (AttributeError, OSError):
        return False  # no embedded GTK application or GLib older than 2.74


async def close(page, player) -> None:
    """Finish the page and renderer before quitting the embedded desktop client."""
    if sys.platform != "linux" or not is_packaged():
        await anim.close_desktop(page, player)
        return
    try:
        await anim.close_desktop(page, player, destroy=False)
    finally:
        if not _quit_gtk():
            try:
                await page.window.destroy()
            except RuntimeError as exc:
                if str(exc) != "Session closed":
                    raise
