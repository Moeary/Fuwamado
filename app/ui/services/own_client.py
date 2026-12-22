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


def command(url: str, pid_file: str, executable: str | None = None) -> list[str]:
    program = Path(executable or sys.executable)
    if sys.platform == "darwin":  # Contents/MacOS/Fuwamado; `open` makes it a second instance
        return ["open", str(program.parents[2]), "-n", "-W", "--args", url, pid_file]
    return [str(program), url, pid_file]


async def _open(page_url: str, assets_dir: str | None, hidden: bool, **_options):
    pid_file = str(Path(tempfile.gettempdir()) / f"fuwamado-{uuid.uuid4().hex}")
    env = {**os.environ, **({"FLET_HIDE_WINDOW_ON_START": "true"} if hidden else {})}
    process = await asyncio.create_subprocess_exec(*command(page_url, pid_file), env=env)
    return process, pid_file


def use() -> None:
    import flet_desktop

    flet_desktop.open_flet_view_async = _open
