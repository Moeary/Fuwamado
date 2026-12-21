"""The start-up check of a build: play a model in the real window and write a JSON report.

``FUWAMADO_SMOKE_MODEL`` names the model.  The report says whether the app
knows it is packaged, which runtimes it found, and whether the window
confirmed a picture that is not empty.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import traceback
from pathlib import Path

from ..paths import app_data_dir, is_packaged
from ..version import __version__
from .stores.viewer import FAILED, READY

TIMEOUT = 60
MEASURE = 3.0  # seconds of playback for the frame rate


async def _play(shell, model: str) -> dict:
    viewer = shell.viewer
    started = time.monotonic()
    await shell.open_model(model)
    async with asyncio.timeout(TIMEOUT):
        while viewer.state.phase not in (READY, FAILED):
            await asyncio.sleep(0.05)
    if viewer.state.phase == FAILED:
        raise RuntimeError(viewer.state.error)
    ready = time.monotonic() - started
    frame = await viewer.player.flush(timeout=TIMEOUT)
    count, since = viewer.player.frames_rendered, time.monotonic()
    await asyncio.sleep(MEASURE)
    rate = (viewer.player.frames_rendered - count) / (time.monotonic() - since)
    return {
        "name": viewer.state.name, "kind": viewer.state.kind, "version": viewer.state.version,
        "actions": len(viewer.state.actions), "ready_seconds": round(ready, 2), "fps": round(rate, 1),
        "picture": [frame.width, frame.height], "drawn": any(frame.pixels),
    }


async def run(shell, target: Path) -> None:
    report = {"version": __version__, "python": sys.version.split()[0], "packaged": is_packaged(),
              "data_dir": str(app_data_dir()), "spine": list(shell.state.runtimes.spine),
              "live2d": shell.state.runtimes.live2d_code or "ready"}
    try:
        if model := os.environ.get("FUWAMADO_SMOKE_MODEL"):
            report["model"] = await _play(shell, model)
    except Exception:
        report["error"] = traceback.format_exc()
    await asyncio.to_thread(target.write_text, json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    await shell.close()
