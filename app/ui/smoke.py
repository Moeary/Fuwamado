"""The start-up check of a build: use the main features in the real window and write a JSON report.

``FUWAMADO_SMOKE_MODEL`` names a Spine model.  The report says whether the app
knows it is packaged, which runtimes it found, and whether the window
confirmed a picture that is not empty.  Then it converts the model, opens the
result in the editor, saves a copy, and starts the two
kinds of helper process: these are what a build breaks without the source
noticing (libraries left out, child processes started another way).
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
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


async def _desktop(shell) -> dict:
    """The model in a window of its own, which a build draws with itself instead of a downloaded client."""
    store = shell.desktop
    async with asyncio.timeout(TIMEOUT):
        await store.put()
    if not store.state.pets:
        raise RuntimeError("The model did not get onto the desktop")
    window = next(iter(store._windows.values()))
    shown = {"size": list(window.size), "drawn": any((await window.player.flush(timeout=TIMEOUT)).pixels)}
    await store.dismiss()
    return shown


async def _edit(shell, model: str, folder: Path) -> dict:
    from ..studio.spine_converter import convert_spine

    converted = await asyncio.to_thread(convert_spine, model, folder / "converted")
    editor = shell.editor
    shell.select("editor")
    await editor.open(converted.skeleton_path)
    async with asyncio.timeout(TIMEOUT):
        while editor.state.phase not in (READY, FAILED):
            await asyncio.sleep(0.05)
    if editor.state.phase == FAILED:
        raise RuntimeError(editor.state.error)
    frame = await editor.player.flush(timeout=TIMEOUT)
    saved = await editor.save_copy(folder / "saved")
    return {"converted": converted.skeleton_path.name, "drawn": any(frame.pixels),
            "saved": sorted(path.suffix for path in saved.iterdir())}


async def _helpers(folder: Path) -> dict:
    """The PSD worker and the MCP server as an assistant starts it: with little of our environment."""
    import cv2
    import psd_tools
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from ..studio import mcp_launch
    from ..studio.paths import python_command

    command = python_command("psd_worker", "--help")
    worker = await asyncio.to_thread(subprocess.run, command, capture_output=True, text=True, timeout=TIMEOUT, check=False)
    launch = mcp_launch.animation_mcp_launch(folder)
    with (folder / "mcp.log").open("w+", encoding="utf-8") as log:
        try:
            async with asyncio.timeout(TIMEOUT), stdio_client(StdioServerParameters(**launch), errlog=log) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    tools = [tool.name for tool in (await session.list_tools()).tools]
        except Exception as exc:
            log.seek(0)
            raise RuntimeError(f"MCP server: {log.read()[-2000:]}") from exc
    return {"psd_worker": "--job-file" in worker.stdout or worker.stderr[-500:], "mcp_tools": len(tools),
            "opencv": cv2.__version__, "psd_tools": psd_tools.__version__}


def _situation(shell) -> dict:
    """What to look at when a picture does not appear."""
    page, viewer = shell.page, shell.viewer
    player = viewer.player
    return {"size": [page.width, page.height], "visible": page.window.visible, "focused": page.window.focused,
            "minimized": page.window.minimized, "phase": viewer.state.phase, "player": None if player is None else {
                "mounted": player.mounted, "renderer": player.renderer_pid, "frames": player.frames_rendered,
                "error": player.last_error, "size": [player.width, player.height]}}


async def run(shell, target: Path) -> None:
    report = {"version": __version__, "python": sys.version.split()[0], "packaged": is_packaged(),
              "data_dir": str(app_data_dir()), "spine": list(shell.state.runtimes.spine),
              "live2d": shell.state.runtimes.live2d_code or "ready"}
    try:
        if model := os.environ.get("FUWAMADO_SMOKE_MODEL"):
            report["model"] = await _play(shell, model)
            report["desktop"] = await _desktop(shell)
            with tempfile.TemporaryDirectory() as folder:
                report["editor"] = await _edit(shell, model, Path(folder))
                report["helpers"] = await _helpers(Path(folder))
    except Exception:
        report["error"], report["window"] = traceback.format_exc(), _situation(shell)
    await asyncio.to_thread(target.write_text, json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    await shell.close()
