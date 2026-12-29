"""Exercise the workbench and temporary wallpaper windows. All copies close on exit."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from check_stage import ROOT, capture, exercise, ready, wait_for


async def check(shell, folder):
    import flet as ft
    import flet_anim as anim
    from pages import walk

    from app.i18n import tr
    from app.ui import routes
    from app.ui.layout import LayoutState

    def item(key):
        return next((c for c in walk(shell.page.views[0]) if getattr(c, "key", None) == key), None)

    async def click(key):
        control = await wait_for(lambda: item(key))
        assert not control.disabled, key
        control.on_click(None)

    async def choose(key, value):
        control = await wait_for(lambda: item(key))
        control.on_change(SimpleNamespace(control=SimpleNamespace(selected=[value])))

    async def motion(key):
        dropdown = await wait_for(lambda: item(key))
        value = next(option.key for option in dropdown.options if option.text == "wave")
        dropdown.on_select(SimpleNamespace(control=SimpleNamespace(value=value)))
        await wait_for(lambda: item(key) and item(key).value == value)

    async def resize(width, height):
        shell.page.window.width, shell.page.window.height = width, height
        shell.page.update()
        await wait_for(lambda: shell.state.layout.compact == LayoutState(width, height).compact)
        await asyncio.sleep(.4)

    async def place(path):
        await click("desktop-add")
        assert shell.state.destination == routes.LIBRARY and shell.state.placing
        await shell.open_model(path)
        await ready(shell.viewer)
        previous = len(shell.desktop.state.pets)
        await click("place-model")
        await wait_for(lambda: len(shell.desktop.state.pets) == previous + 1)
        await wait_for(lambda: shell.state.destination == routes.DESKTOP)
        pet = shell.desktop.state.pets[-1]
        assert pet.mode == "wallpaper" and pet.click_through and pet.visible
        assert not shell.state.placing and shell.desktop.state.selected == pet.number
        assert shell.desktop.portraits[pet.number]
        return pet.number

    lumi = anim.sample("spine")
    viewer = shell.viewer
    await shell.open_model(lumi)
    await ready(viewer)
    player = viewer.player
    if not player.paused:
        viewer.toggle_play()
    await player.flush()
    start = viewer.playhead
    await click("arrange")
    await wait_for(lambda: item("cast-picture"))
    await choose("cast-tab", "place")
    scale = tr("Scale (%)", "大小 (%)", "拡大率 (%)")
    field = await wait_for(lambda: item(f"{scale}:100:0"))
    field.on_submit(SimpleNamespace(control=SimpleNamespace(value="74")))
    await wait_for(lambda: shell.trial.draft.layer.marks[0].scale == .74)
    await choose("cast-tab", "layers")
    await click("cast-copy")
    await motion("cast-motion-1")
    await click("cast-arrange")
    left, right = shell.trial.draft.cast.layers
    assert (left.take.clip.label, right.take.clip.label) == ("idle", "wave")
    assert left.marks[0].x < 0 < right.marks[0].x
    item("cast-time").on_change(SimpleNamespace(control=SimpleNamespace(value=.65)))
    await wait_for(lambda: item("cast-time").value == .65)
    await wait_for(lambda: not any(isinstance(c, ft.ProgressRing) for c in walk(item("cast-drag"))))
    saved = shell.trial.draft.cast.data()
    await capture(shell, "ensemble")
    await choose("arrange-tabs", "sequence")
    await wait_for(lambda: item("sequence-picture"))
    await motion("take-choice")
    await click("take-add")
    await wait_for(lambda: item("take-1-start"))
    assert viewer.sequence_draft[1].current.take.clip.label == "wave"
    assert abs(item("sequence-time").value - left.duration) < .01
    cursor = left.duration + .55
    item("sequence-time").on_change(SimpleNamespace(control=SimpleNamespace(value=cursor)))
    await wait_for(lambda: item("sequence-time").value == cursor)
    field = item("take-1-start")
    field.on_change(SimpleNamespace(control=SimpleNamespace(value="-")))
    await wait_for(lambda: item("take-settings").disabled)
    await choose("arrange-tabs", "cast")
    await wait_for(lambda: item("cast-motion-1"))
    assert shell.trial.draft.cast.layers == (left, right)
    await choose("arrange-tabs", "sequence")
    await wait_for(lambda: item("take-1-start") and item("take-1-start").value == "-")
    item("take-1-start").on_change(SimpleNamespace(control=SimpleNamespace(value="0.1")))
    await wait_for(lambda: not item("take-settings").disabled)
    await wait_for(lambda: item("sequence-picture"))
    assert item("sequence-time").value == cursor, (item("sequence-time").value, cursor)
    await capture(shell, "sequence-ready")
    await click("sequence-play")
    await wait_for(lambda: item("sequence-movie"))
    compact = shell.state.layout.compact
    await resize(*((1140, 805) if compact else (390, 768)))
    await wait_for(lambda: item("sequence-movie"))
    assert item("take-1-start").value == "0.1"
    assert viewer.player is player and player.mounted
    await capture(shell, "sequence-loop")
    await click("arrange-back")
    assert shell.trial is None and shell.state.destination == routes.VIEWER
    assert shell.arrange("sequence")
    await wait_for(lambda: item("take-1-start") and item("take-1-start").value == "0.1")
    await wait_for(lambda: item("sequence-picture"))
    assert item("sequence-time").value == cursor
    # A new trial rebinds the saved tracks to a fresh primary Source.
    assert shell.trial.draft.cast.data() == saved
    assert shell.trial.draft.index == 1 and shell.trial.draft.time == .65
    assert all(layer.source is shell.trial.primary for layer in shell.trial.draft.cast.layers)
    shell.go_back()
    await ready(viewer)
    assert viewer.player is player and player.paused and viewer.playhead == start
    print("Two arrangements, unfinished entry, loop, resize and rapid re-entry kept the original paused player", flush=True)

    await resize(*((420, 740) if compact else (1140, 805)))
    shell.enter(routes.TOOLS)
    await wait_for(lambda: item("tool-convert"))
    await capture(shell, "tools")
    await click("tool-convert")
    assert shell.state.destination == routes.TOOL
    await capture(shell, "convert")
    await shell.open_model(lumi)
    await ready(viewer)
    await click("stage-back")
    assert shell.state.destination == routes.TOOL
    shell.go_back()
    assert shell.state.destination == routes.TOOLS
    print("Tool result returned through its own page to the hub", flush=True)
    converter = shell.tools.convert
    if converter.ready:
        await click("tool-convert")
        await converter.add([lumi])
        converter.state.target = "3.8.99"
        converter.state.output = str(folder / "converted")
        converter.state.project = False
        job = asyncio.create_task(converter.start())
        await asyncio.sleep(0)
        shell.go_back()
        assert await job == (1, 0), converter.state.items
        await wait_for(lambda: item("result-preview"))
        await capture(shell, "results")
        await click("tool-convert")
        await capture(shell, "converted")
        await click("page-back")
        await click("result-preview")
        await wait_for(lambda: shell.state.destination == routes.VIEWER)
        await ready(viewer)
        assert viewer.state.origin == str(converter.state.items[0].result.skeleton_path)
        await click("stage-back")
        assert shell.state.destination == routes.TOOLS
        converter.clear()
        await wait_for(lambda: not item("result-preview"))
        print("Conversion continued off-page, opened the actual result, returned and cleared the shortcut", flush=True)

    shell.enter(routes.DESKTOP)
    try:
        number = await place(lumi)
        await click(f"pet-play-{number}")
        await wait_for(lambda: shell.desktop.state.pets[0].paused)
        await click(f"pet-play-{number}")
        await wait_for(lambda: not shell.desktop.state.pets[0].paused)
        await choose(f"pet-layer-{number}", "desktop")
        await wait_for(lambda: shell.desktop.state.pets[0].mode == "desktop")
        await choose(f"pet-layer-{number}", "wallpaper")
        await wait_for(lambda: shell.desktop.state.pets[0].mode == "wallpaper")
        await capture(shell, "wallpaper")
        haru = ROOT / ".models/live2d/Haru/Haru.model3.json"
        if haru.is_file() and anim.available("live2d"):
            other = await place(haru)
            await click(f"pet-{number}")
            await wait_for(lambda: item(f"pet-play-{number}"))
            await capture(shell, "pair")
            await click(f"pet-dismiss-{number}")
            await wait_for(lambda: shell.desktop.state.selected == other)
            assert number not in shell.desktop.portraits
        selected = shell.desktop.state.selected
        await click(f"pet-dismiss-{selected}")
        await wait_for(lambda: not shell.desktop.state.pets)
        assert not shell.desktop.portraits
        assert isinstance(await wait_for(lambda: item("desktop-add")), ft.FilledButton)
        print("Wallpaper behind apps, pause, layer changes, selection and cleanup verified", flush=True)
    finally:
        await shell.desktop.dismiss()


if __name__ == "__main__":
    import flet_anim as anim

    exercise(__doc__, anim.sample("spine"), "spine", check)
