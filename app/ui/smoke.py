"""The start-up check of a build: use the main features in the real window and write a JSON report.

Play the app's own Lumi by default. The report says whether the app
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

from ..core.runtimes import demo_model
from ..paths import ROOT, app_data_dir, is_packaged, windows_portable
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


async def _background(shell, player) -> dict:
    """Exercise the installed native helper without installing a login item."""
    from ..desktop.login import FLAG, command

    store = shell.resident
    await store.apply("keep_running", True)
    try:
        async with asyncio.timeout(12):
            while not store.state.status.tray:
                if store.state.problem:
                    raise RuntimeError(store.state.problem)
                await asyncio.sleep(.1)
        launcher = command()
        if windows_portable():
            exe = ROOT.parent / "Fuwamado.exe"
            if launcher != [str(exe), FLAG] or not exe.is_file():
                raise RuntimeError("Unexpected portable login command")
        elif launcher[-1] != sys.executable or not Path(sys.executable).is_file():
            raise RuntimeError("Unexpected packaged login command")
        await shell.page.window.close()
        async with asyncio.timeout(10):
            while not store.state.hidden:
                await asyncio.sleep(.1)
            count = player.frames_rendered
            while player.frames_rendered < count + 4:
                await asyncio.sleep(.1)
        await store.dispatch("show")
        if store.state.hidden or not shell.page.window.visible:
            raise RuntimeError("Could not restore the hidden manager")
        return {"tray": True, "frames": player.frames_rendered - count}
    finally:
        await store.apply("keep_running", False)


async def _desktop(shell, *, keep_wallpaper: bool = False) -> dict:
    """The model in a window of its own, which a build draws with itself instead of a downloaded client."""
    store = shell.desktop
    earlier = list(store._windows.values())
    async with asyncio.timeout(TIMEOUT):
        await store.put()
    if len(store.state.pets) != len(earlier) + 1:
        raise RuntimeError("The model did not get onto the desktop")
    number = store.state.pets[-1].number
    window = store._windows[number]
    shown = {"size": list(window.size), "drawn": any((await window.player.flush(timeout=TIMEOUT)).pixels)}
    if os.environ.get("FUWAMADO_SMOKE_RESIDENT"):
        # Exercise the tray action before switching to the native wallpaper.
        # An apparently visible GTK client can have a stalled image channel.
        await store.hide_all()
        if window.settings.visible:
            raise RuntimeError("Could not hide the floating model")
        await store.hide_all()
        if window.closed or not window.settings.visible:
            raise RuntimeError("Could not restore the floating model")
        count = window.player.frames_rendered
        async with asyncio.timeout(10):
            while window.player.frames_rendered < count + 2:
                await asyncio.sleep(.05)
        shown["resumed_frames"] = window.player.frames_rendered - count
    if not earlier and os.environ.get("FUWAMADO_SMOKE_RESIDENT") and not os.environ.get("FUWAMADO_SMOKE_WALLPAPER"):
        shown["resident"] = await _background(shell, window.player)
    if os.environ.get("FUWAMADO_SMOKE_WALLPAPER"):
        await store.configure(number, mode="desktop")
        if window.settings.pinned or window.settings.mode != "desktop":
            raise RuntimeError("The desktop mode did not unpin the window")
        await store.configure(number, mode="wallpaper")
        if window.settings.mode != "wallpaper" or not window.settings.click_through:
            raise RuntimeError("The wallpaper is not active")
        await store.move(number, -32, -32)
        await store.configure(number, scale=0.8, opacity=0.9)
        count = window.player.frames_rendered
        other_counts = [other.player.frames_rendered for other in earlier]
        await asyncio.sleep(1)
        shown.update(wallpaper=window.backend, frames=window.player.frames_rendered - count)
        if sys.platform == "darwin" and not shown["frames"]:
            from flet_anim.pet import _macos

            if _macos.display_asleep():
                raise RuntimeError("macOS suspends wallpaper playback while the display sleeps. Test with the display awake.")
        if earlier:
            shown["other_frames"] = [w.player.frames_rendered - n for w, n in zip(earlier, other_counts, strict=True)]
            if min(shown["other_frames"]) <= 0:
                raise RuntimeError("Switching models stopped an existing wallpaper")
        if not shown["frames"] or window.settings.scale != 0.8 or window.settings.opacity != 0.9:
            raise RuntimeError("The wallpaper did not play or resize")
        if not earlier and os.environ.get("FUWAMADO_SMOKE_RESIDENT"):
            shown["resident"] = await _background(shell, window.player)
        if keep_wallpaper:
            return shown
        await store.configure(number, visible=False)
        await store.recover(number)
        if not window.settings.pinned or window.settings.click_through or not window.settings.visible:
            raise RuntimeError("The wallpaper could not be recovered")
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


async def _phone(store) -> bool:
    """Test only the loopback interface. Never put an access token in a build log."""
    import urllib.request

    if not store.available():
        return False
    if not await store.start(local_only=True):
        raise RuntimeError("The phone service could not be started")

    def login():
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor())
        with opener.open(store.url, timeout=10) as response:
            response.read()
        with opener.open(store.url.split("?")[0], timeout=10) as response:
            page = response.read()
            return (b"flutter_bootstrap.js" in page and b'flet.webRenderer="canvaskit"' in page
                    and b'rel="manifest"' not in page and store.qr().startswith(b"\x89PNG"))

    try:
        return await asyncio.to_thread(login)
    finally:
        await store.stop()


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
        if shell.state.runtimes.live2d:
            from flet_anim.diagnostics import probe

            result = (await probe("live2d"))["live2d"]
            report["cubism"] = result["status"]
            if result["status"] != "initialized":
                raise RuntimeError(result.get("message", "Cubism could not be initialized"))
        else:
            report["cubism"] = "absent"
        report["phone"] = await _phone(shell.phone)
        if source := os.environ.get("FUWAMADO_SMOKE_MODEL") or demo_model():
            model = str(source)
            report["model"] = await _play(shell, model)
            live2d = os.environ.get("FUWAMADO_SMOKE_LIVE2D")
            report["desktop"] = await _desktop(shell, keep_wallpaper=bool(live2d))
            if live2d:
                report["live2d_model"] = await _play(shell, live2d)
                if os.environ.get("FUWAMADO_SMOKE_WALLPAPER"):
                    report["live2d_desktop"] = await _desktop(shell)
            with tempfile.TemporaryDirectory() as folder:
                report["editor"] = await _edit(shell, model, Path(folder))
                report["helpers"] = await _helpers(Path(folder))
    except Exception:
        report["error"], report["window"] = traceback.format_exc(), _situation(shell)
    await asyncio.to_thread(target.write_text, json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    await shell.close()
