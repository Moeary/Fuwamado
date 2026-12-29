"""The data folder in the browser's own storage, and folders sent from send.html.

Python's files are in memory.  ``DATA`` is an IDBFS folder: read from
IndexedDB when the app starts and written back a moment after something in it
changed.  Only one tab writes; a second one would overwrite what the first
one saved, so it works in memory and says so.
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

import js
import pyodide_js
from pyodide.ffi import create_proxy, to_js

from ..ui.services import transfer
from .saving import Saves

_log = logging.getLogger(__name__)

DATA = "/data"  # as main.py sets FUWAMADO_DATA_DIR
LOCK = "fuwamado-data"

_keep: list = []  # proxies JavaScript calls later
owner = True  # whether this tab writes


def _sync(load: bool) -> asyncio.Future:
    done = asyncio.get_running_loop().create_future()

    def finished(error=None) -> None:
        proxy.destroy()
        if done.done():
            return
        if error:
            done.set_exception(OSError(f"The browser's storage failed: {error}"))
        else:
            done.set_result(None)

    proxy = create_proxy(finished)
    pyodide_js.FS.syncfs(load, proxy)
    return done


async def _claim() -> bool:
    """True for the first tab; the browser frees the lock when the tab closes."""
    answer = asyncio.get_running_loop().create_future()

    def granted(lock):
        answer.set_result(bool(lock))  # JavaScript's null is not None here
        return js.Promise.new(forever) if lock else None

    forever = create_proxy(lambda *_args: None)
    call = create_proxy(granted)
    _keep.extend((forever, call))
    request = js.navigator.locks.request(LOCK, to_js({"ifAvailable": True}, dict_converter=js.Object.fromEntries), call)
    _keep.append(request)
    return await answer


async def open_data() -> None:
    global owner
    fs = pyodide_js.FS
    fs.mkdirTree(DATA)
    try:
        owner = await _claim()
        fs.mount(fs.filesystems.IDBFS, js.Object.new(), DATA)
        await _sync(True)
    except Exception:  # private windows of some browsers have no storage
        _log.exception("The browser's storage cannot be used; everything is lost when the tab closes")
        owner = False


def _state() -> tuple[int, int, int]:
    """Changes when a file is written, made or removed."""
    count = size = latest = 0
    for folder, _dirs, files in os.walk(DATA):
        for name in files:
            stat = os.stat(os.path.join(folder, name))
            count, size, latest = count + 1, size + stat.st_size, max(latest, stat.st_mtime_ns)
    return count, size, latest


def keep_saving(page, library, on_error) -> None:
    """Only the tab holding the data lock writes, including on Android."""
    if not owner:
        return
    saves = Saves(_state, lambda: _sync(False), on_error)

    async def changed(_event):
        if not page.app_visible:
            saves.request()

    page.on_app_lifecycle_state_change = changed
    library.on_change = saves.request
    page.run_task(saves.run)
    page.update()


# ── folders from send.html ───────────────────────────────────────────────────


class Folders:
    """Answers the page through a BroadcastChannel; see the script in app/server/send.html."""

    def __init__(self):
        self._waiting: dict[str, tuple[Path, asyncio.Future]] = {}
        self._channel = js.BroadcastChannel.new("fuwamado-files")
        self._heard = create_proxy(self._message)
        self._channel.onmessage = self._heard

    def open_ticket(self, key: str, folder: Path, arrived: asyncio.Future) -> None:
        self._waiting[key] = (folder, arrived)

    def close_ticket(self, key: str) -> None:
        self._waiting.pop(key, None)

    def _say(self, key: str, **content) -> None:
        self._channel.postMessage(to_js({"ticket": key, **content}, dict_converter=js.Object.fromEntries))

    async def _message(self, event) -> None:
        files, key = getattr(event.data, "files", None), event.data.ticket
        if files is None or key not in self._waiting:
            return
        folder, arrived = self._waiting[key]
        self._say(key, part=0)
        try:
            for index in range(files.length):
                item = files[index]
                target = transfer.inside(folder, item.path)
                target.parent.mkdir(parents=True, exist_ok=True)
                data = await item.file.arrayBuffer()
                with target.open("wb") as stream:
                    data.to_file(stream)
                self._say(key, part=(index + 1) / files.length)
        except Exception as exc:
            _log.exception("Could not take the folder")
            self._say(key, error=str(exc))
            return
        self._say(key, done=True)
        if not arrived.done():
            arrived.set_result(files.length)
