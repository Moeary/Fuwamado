"""One slow job at a time in a thread, with its name, progress and a way to cancel it."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

from ...i18n import tr
from ...studio.animation_editing import AnimationEditingError

REFUSED = (AnimationEditingError, ValueError, OSError, RuntimeError, KeyError)  # what app/studio raises for a bad request


class Jobs:
    """For a store whose observable ``state`` has ``busy`` (the job's name) and ``progress``."""

    _cancel = False

    async def run(self, title: str, work: Callable, *args):
        """``work`` gets ``progress(part)`` and ``cancelled()`` first."""
        state = self.state
        if state.busy:
            raise RuntimeError(tr("Another task is still running.", "另一项任务仍在进行。", "別の処理が実行中です。"))
        self._cancel = False
        state.busy, state.progress = title, None
        loop = asyncio.get_running_loop()

        def progress(part: float) -> None:
            loop.call_soon_threadsafe(self._progress, part)

        try:
            return await asyncio.to_thread(work, progress, lambda: self._cancel, *args)
        finally:
            state.busy, state.progress = "", None

    def _progress(self, part: float) -> None:
        if self.state.busy:  # the last report may arrive after the end
            self.state.progress = part

    def cancel(self) -> None:
        self._cancel = True


def free_path(folder: Path, name: str) -> Path:
    """A name nothing has yet in ``folder``."""
    target, number = folder / name, 1
    while target.exists():
        number += 1
        target = folder / f"{name} {number}"
    return target


__all__ = ["REFUSED", "Jobs", "free_path"]
