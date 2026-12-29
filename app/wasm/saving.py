"""Serialize browser writes. A change during a write requests another pass."""
from __future__ import annotations

import asyncio
import logging

_log = logging.getLogger(__name__)


class Saves:
    def __init__(self, state, write, on_error, *, interval: float = 2.0):
        self._state, self._write, self._on_error = state, write, on_error
        self._interval = interval
        self._pending = asyncio.Event()

    def request(self) -> None:
        self._pending.set()

    async def run(self) -> None:
        saved, failed = None, False
        while True:
            try:
                await asyncio.wait_for(self._pending.wait(), self._interval)
            except TimeoutError:
                pass  # also check for changes made outside the library, e.g. thumbnails
            urgent = self._pending.is_set()
            self._pending.clear()
            try:
                now = self._state()
                if not urgent and not failed and now == saved:
                    continue
                await self._write()
                saved, failed = now, False
            except OSError as exc:
                _log.warning("%s", exc)
                if not failed:
                    self._on_error(exc)
                failed = True
