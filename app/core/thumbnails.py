"""Thumbnails of library models, rendered off screen and cached as WebP.

Every live player owns a renderer process with its own copy of the textures,
so a grid of live players would fill the memory.  The library shows still
pictures instead, made one at a time in the background.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from collections.abc import Callable
from pathlib import Path

from .loading import load_model
from .models import LibraryEntry

_log = logging.getLogger(__name__)

WIDTH, HEIGHT = 400, 500
TIMEOUT = 40
_REVISION = 1  # raise it when thumbnails should be made again


def cache_file(folder: Path, entry: LibraryEntry) -> Path:
    digest = hashlib.sha256(repr((_REVISION, WIDTH, HEIGHT, *entry.signature)).encode()).hexdigest()
    return folder / digest[:2] / f"{digest[:32]}.webp"


async def render(entry: LibraryEntry, target: Path) -> None:
    model = await asyncio.to_thread(load_model, entry.path)
    frame = await model.preview(width=WIDTH, height=HEIGHT, timeout=TIMEOUT)

    def save() -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(f"{target.stem}.{os.getpid()}.tmp")
        frame.image().save(part, "WEBP", quality=88)
        os.replace(part, target)

    await asyncio.to_thread(save)


class ThumbnailQueue:
    """Renders wanted thumbnails one after another; runs on the interface's event loop.

    ``on_done(entry, path or None)`` reports each result.  ``want`` replaces
    what still waits, so the cards on screen now come first.  A model that
    failed is not tried again until its file changes or ``retry`` is called.
    """

    def __init__(self, folder: Path, on_done: Callable[[LibraryEntry, Path | None], None], *, renderer=render):
        self.folder = folder
        self._on_done = on_done
        self._render = renderer
        self._waiting: list[LibraryEntry] = []
        self._failed: set[tuple[str, int, int]] = set()
        self._task: asyncio.Task[None] | None = None
        self._closed = False

    def cached(self, entry: LibraryEntry) -> Path | None:
        path = cache_file(self.folder, entry)
        return path if path.is_file() else None

    def failed(self, entry: LibraryEntry) -> bool:
        return entry.signature in self._failed

    def want(self, entries: list[LibraryEntry]) -> None:
        if self._closed:
            return
        self._waiting = [e for e in entries if e.signature not in self._failed]
        if self._waiting and (self._task is None or self._task.done()):
            self._task = asyncio.get_running_loop().create_task(self._run())

    def retry(self) -> None:
        self._failed.clear()

    async def _run(self) -> None:
        while self._waiting:
            entry = self._waiting.pop(0)
            target = cache_file(self.folder, entry)
            if not target.is_file():
                try:
                    await self._render(entry, target)
                except Exception as exc:  # one broken model must not stop the others
                    _log.warning("No thumbnail for %s: %s", entry.path, exc)
                    self._failed.add(entry.signature)
                    self._on_done(entry, None)
                    continue
            self._on_done(entry, target)

    async def close(self) -> None:
        self._closed = True
        self._waiting.clear()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
