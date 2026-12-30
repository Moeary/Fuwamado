"""A real Flet window, a real tray helper, and an isolated Lumi. Never install a login item."""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from check_stage import capture, exercise, ready, wait_for


async def verify(shell, folder: Path):
    import flet_anim as anim
    from pages import walk

    from app.config import app_config
    from app.ui import routes

    async def control(key):
        return await wait_for(lambda: next((c for c in walk([shell.page.views[0], shell.page._dialogs.controls])
                                           if getattr(c, "key", "") == key), None))

    desktop, resident = shell.desktop, shell.resident
    page = shell.page
    page.title = "Fuwamado"  # Match the development client's identity in main.py.
    page.update()
    assert app_config.path.is_relative_to(folder)
    assert not app_config.get("keep_running")
    await shell.open_model(anim.sample("spine"))
    await ready(shell.viewer)
    view = shell.viewer
    view.play_action(next(a.index for a in view.state.actions if a.motion == "idle"))
    view.state.playlist = tuple(a.index for a in view.state.actions)
    view.set_play_mode("sequence")
    view.set_range(.1, .9)
    number = await desktop.put("wallpaper")
    assert number and desktop.state.pets[0].play_mode == "sequence"
    shell.enter(routes.DESKTOP)
    await control(f"pet-queue-{number}")
    await wait_for(lambda: desktop.state.pets[0].motion == 1)
    await desktop.save_layout("Lumi")
    assert shell.library.library.desktop("Lumi")[0][1]["playback"]["playlist"] == ["idle", "wave"]
    await capture(shell, "desktop-queue")
    (await control("desktop-preferences")).on_click(None)
    await control("keep_running")
    await resident.apply("keep_running", True)
    await wait_for(lambda: resident.state.status.tray)
    await capture(shell, "resident")
    shell.dismiss_dialog()
    print("Menu ready. Marked playback advanced to wave and saved both keys.", flush=True)
    player = desktop._windows[number].player
    sentinel = folder / "temp" / "source-999999999-previous"
    sentinel.mkdir(parents=True)
    native_hidden = asyncio.Event()
    original = page.window.on_event

    async def events(event):
        if event.type.value in ("hide", "minimize"):
            native_hidden.set()
        await original(event)

    page.window.on_event = events
    page.update()

    def hidden():
        # Sway moves the manager to the scratchpad without unmapping the GTK window.
        return resident.state.hidden and (native_hidden.is_set() or resident._sway is not None)

    await page.window.close()
    await wait_for(hidden)
    start = player.frames_rendered
    await wait_for(lambda: player.frames_rendered >= start + 6)
    # A fresh process using this library should activate the running manager,
    # never enter bootstrap, start a second renderer or tidy its source folder.
    main = Path(__file__).resolve().parents[2] / "main.py"
    env = {key: value for key, value in os.environ.items() if key not in ("FLET_SERVER_PORT", "FLET_SERVER_IP")}
    second = await asyncio.create_subprocess_exec(sys.executable, str(main), env=env)
    try:
        assert await asyncio.wait_for(second.wait(), 20) == 0
    finally:
        if second.returncode is None:
            second.terminate()
            await second.wait()
    await wait_for(lambda: page.window.visible and not page.window.minimized and not resident.state.hidden)
    assert resident.reopened and desktop._windows[number].player is player and sentinel.is_dir()
    await capture(shell, "reopened")
    print("Kept rendering during a native close. A second launch restored the original window.", flush=True)
    await resident.dispatch("pause")
    assert player.paused
    await resident.dispatch("visibility")
    assert not desktop._windows[number].settings.visible
    await desktop.save_layout()
    raw = shell.library.library.desktop("Lumi")[0][1]
    assert raw["window"]["visible"] and not raw["paused"]
    await resident.dispatch("visibility")
    await resident.dispatch("pause")
    desktop.power(fullscreen=True, on_battery=True)
    assert player.paused and player.fps == 15
    desktop.power(fullscreen=False, on_battery=False)
    assert not player.paused and player.fps == app_config.get("render_fps")
    native_hidden.clear()
    await page.window.close()
    await wait_for(hidden)
    resident._host.process.terminate()  # kill only our own empty controls helper
    # The client can deliver its last hide event after the store requested show.
    await wait_for(lambda: resident._host is None and not resident.state.hidden and not resident.state.status.tray
                   and page.window.visible and not page.window.minimized)
    recovered = player.frames_rendered
    await wait_for(lambda: player.frames_rendered >= recovered + 4)
    await resident.apply("keep_running", False)
    print("Recovered after tray failure. Power and group controls preserved the saved layout.", flush=True)


if __name__ == "__main__":
    import flet_anim as anim

    exercise(__doc__, anim.sample("spine"), "spine", verify)
