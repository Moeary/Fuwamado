"""Shared desktop checks. Use a private workspace and a real Flet window."""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import logging
import os
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]


async def capture(shell, name):
    """Optional local evidence of a real Flet layout. Off in unattended checks."""
    if directory := os.environ.get("FUWAMADO_SHOTS"):
        import flet as ft
        for dialog in shell.page._dialogs.controls:
            if isinstance(dialog, ft.SnackBar) and dialog.open:
                dialog.open = False
                dialog.update()
        store = shell.editor if shell.stage == "editor" else shell.viewer
        suffix = "compact" if shell.state.layout.compact else "wide"
        target = Path(directory) / f"{store.state.kind}-{name}-{suffix}.png"
        await asyncio.sleep(.38)
        data = await shell.page.take_screenshot(pixel_ratio=1)
        if not data:
            raise RuntimeError(f"Window screenshot failed: {target}")
        # In release Flutter builds an invalid child can leave a large flat
        # gray rectangle even while all Python control callbacks still work.
        from PIL import Image
        with Image.open(io.BytesIO(data)) as shot:
            rgb = shot.convert("RGB")
            gray_runs = rgb.tobytes().count(bytes([196]) * (96 * 3))
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
        if gray_runs >= 64:
            raise RuntimeError(f"Check the layout for a Flutter error widget: {target.name}")


async def wait_for(check):
    async with asyncio.timeout(25):
        while not (value := check()):
            await asyncio.sleep(0.05)
        return value


async def clicks(shell):
    import flet as ft
    from pages import walk

    from app.core import reactions
    from app.presentation.viewport import Stage
    from app.ui.components.reaction_dialog import show_clicks

    store = shell.viewer
    player, state = store.player, store.state
    action = next(a for a in state.actions if a.index != state.action and (a.duration or 0.) >= .3)
    current = state.actions[state.action]
    marks, speed, paused = state.play_range, state.speed, player.paused
    show_clicks(shell)
    pick = await wait_for(lambda: dialog_control(shell, ft.GestureDetector, key="click-pick"))
    await wait_for(lambda: dialog_control(shell, ft.Image))
    pick = dialog_control(shell, ft.GestureDetector, key="click-pick")
    image = (await player.flush()).image()
    stage = Stage(pick.content.width, pick.content.height, image.size)
    w, h = stage.shown
    for col, row in ((.5, .24), (.5, .5), (.48, .36), (.6, .42), (.5, .6), (.57, .58)):
        hit = await player.hit_test(col * image.width, row * image.height)
        if reactions.targets(hit):
            break
    assert reactions.targets(hit)
    pos = ft.Offset(stage.width / 2 + (col - .5) * w, stage.height / 2 + (row - .5) * h)
    await pick.on_tap_up(SimpleNamespace(local_position=pos))
    await wait_for(lambda: any(getattr(c, "text", "").startswith("●") for c in
                               walk(dialog_control(shell, ft.Dropdown, label="命中目标")) if isinstance(c, ft.DropdownOption)))
    row = await wait_for(lambda: dialog_control(shell, ft.Container, key="choice:" + action.key))
    row.on_click(None)
    await wait_for(lambda: dialog_control(shell, ft.Container, key="choice:" + action.key).content.controls[0].value)
    await capture(shell, "clicks")
    dialog_control(shell, ft.FilledButton, key="click-apply").on_click(None)
    assert state.play_range == marks and player.paused == paused
    assert store.reactions.profile.rules[0].target == reactions.targets(hit)[0]
    data = shell.library.library.record(state.origin, "clicks", reactions.catalog(state.actions))
    assert reactions.Profile.read(data) == store.reactions.profile
    assert not store._click_file().exists()
    was_enabled = "react_to_clicks" in state.effects
    state.effects = state.effects | {"react_to_clicks"}
    store._hit(SimpleNamespace(data=hit, control=player), store._generation)
    await player.flush()
    assert player.state["return_to"] and not state.paused, player.state
    assert state.action == current.index and state.play_range == marks and state.speed == speed
    store.play_action(current.index)
    if not was_enabled:
        state.effects = state.effects - {"react_to_clicks"}
    await player.flush()
    print("Bound a click to a motion on a frozen frame, fired it, and preserved the return target", flush=True)


async def focus(shell):
    import flet as ft
    from pages import walk

    store = shell.editor
    before, view = store.time, store.view
    detector = await wait_for(lambda: next((c for c in walk(shell.page.views[0]) if isinstance(c, ft.GestureDetector)
                                            and c.on_scale_update and c.on_scroll), None))
    w, h = store.stage.width, store.stage.height
    at = SimpleNamespace(local_focal_point=ft.Offset(w / 3, h / 2), pointer_count=2)
    detector.on_scale_start(at)
    at.scale = 1.6
    detector.on_scale_update(at)
    detector.on_scale_end(SimpleNamespace(pointer_count=0))
    await store.player.flush()
    assert abs(store.view.zoom - view.zoom * 1.6) < 1e-6
    store.focus_selection()
    await store.player.flush()
    points = store.doc.focus_points()
    assert points
    for coords in zip(*points, strict=True):
        assert abs(min(coords) + max(coords)) < .001, (coords, view, store.view)
    assert store.time == before
    await capture(shell, "focus")
    store._adjust(view)
    await store.player.flush()
    print("Pinch, pan and mirrored selection framing kept the exact timeline position", flush=True)


async def record_drag(shell):
    """Use R and a real timed drag. Nothing changes until the review is confirmed."""
    import flet as ft

    store, doc = shell.editor, shell.editor.doc
    saved = doc.signature()
    tool, bones = doc.state.tool, getattr(doc.state, "bones", False)
    shell.editing.on_key("R")
    assert store.state.recording == "armed"
    await store.player.flush()
    if hasattr(doc, "posing"):
        canvas = doc.session.mesh_data["canvas"]
        x, y = doc.stage_point(canvas["width"] * .49, canvas["height"] * .16)
    else:
        p = store.player.state
        sx, sy, tx, ty = p["projection"]
        w, h = store.stage.shown
        bone = doc.session.bone("head")
        wx, wy, a, _, c, *_ = p["bones"][doc.session.document["bones"].index(bone)]
        x = (store.stage.width + ((wx + a * bone["length"] * .5) * sx + tx) * w) / 2
        y = (store.stage.height - ((wy + c * bone["length"] * .5) * sy + ty) * h) / 2
    store.drag_start(x, y)
    assert store.state.recording == "capturing", (x, y, store.state.recording)
    for i in (2, 5, 8, 6, 3, 0, -2):
        await asyncio.sleep(.035)
        if not store.recorder.take:
            break
        store.drag_move(x + i, y - .65 * i, 0, 0)
    store.drag_end()
    apply = await wait_for(lambda: dialog_control(shell, ft.FilledButton, key="record-apply"))
    assert doc.signature() == saved
    if apply.disabled:
        dialog_control(shell, ft.Checkbox, key="record-replace").on_change(None)
        apply = await wait_for(lambda: dialog_control(shell, ft.FilledButton, key="record-apply", disabled=False))
    graph = dialog_control(shell, ft.GestureDetector, key="record-graph")
    graph.on_tap_up(SimpleNamespace(local_position=ft.Offset(90, 16)))
    await store.player.flush()
    await capture(shell, "record")
    dialog_control(shell, ft.FilledButton, key="record-apply").on_click(None)
    await store.player.flush()
    assert doc.signature() != saved
    store.undo()
    await store.player.flush()
    assert doc.signature() == saved
    doc.set_tool(tool)
    if hasattr(doc.state, "bones") and doc.state.bones != bones:
        doc.toggle_bones()
    await store.player.flush()
    print("Gesture take reviewed, sampled, applied and undone without changing neighboring keys", flush=True)


async def palette(shell, *, editing=False):
    import flet as ft

    from app.ui.components.command_palette import show

    player = (shell.editor if editing else shell.viewer).player
    show(shell)
    query = await wait_for(lambda: dialog_control(shell, ft.TextField, key="stage-query"))
    assert shell.key_catcher
    shell.key_catcher("Arrow Down")
    await asyncio.sleep(.1)
    text = ">导出" if editing else ">gif"
    query.on_change(SimpleNamespace(control=SimpleNamespace(value=text)))
    await wait_for(lambda: dialog_control(shell, ft.Container, key="find-export_animation"))
    await capture(shell, "search" if editing else "find")
    shell.key_catcher("Escape")
    assert shell.key_catcher is None
    if editing:
        show(shell)
        query = await wait_for(lambda: dialog_control(shell, ft.TextField, key="stage-query"))
        query.on_submit(SimpleNamespace(control=SimpleNamespace(value=">guides")))
        await wait_for(lambda: not shell.key_catcher and dialog_control(shell, ft.AlertDialog))
        shell.dismiss_dialog()
    await player.flush()
    assert player is (shell.editor if editing else shell.viewer).player
    print("Searched the active stage without replacing its player", flush=True)


async def ready(store):
    from app.ui.stores.viewer import FAILED, READY

    def loaded():
        if store.state.phase == FAILED:
            raise RuntimeError(store.state.error)
        return store.state.phase == READY and store.player and store.player.mounted and store.player.frames_rendered

    await wait_for(loaded)
    await store.player.flush()


def dialog_control(shell, kind, **fields):
    import flet as ft
    from pages import walk

    dialog = next((d for d in reversed(shell.page._dialogs.controls) if isinstance(d, ft.AlertDialog) and d.open), None)
    if dialog is None:
        return None
    return next((c for c in walk(dialog) if isinstance(c, kind)
                 and all(getattr(c, key, None) == value for key, value in fields.items())), None)


async def scenery(shell, *, editor):
    import flet as ft
    from pages import walk
    from PIL import Image, ImageDraw

    from app.core.scene import Scene
    from app.ui.components.scene_dialog import show_scene
    from app.ui.services import pickers

    store = shell.editor if editor else shell.viewer
    player = store.player
    before = store.time if editor else store.playhead
    original = shell.scenery.layout

    def reference(front):
        return next((c for c in walk(shell.page.views[0]) if isinstance(c, ft.Image) and c.key == f"scenery-{front}"), None)

    with tempfile.TemporaryDirectory() as folder:
        back, front = Path(folder, "paper.png"), Path(folder, "frame.png")
        paper = Image.new("RGB", (512, 320), "#d1e7ee")
        pen = ImageDraw.Draw(paper)
        for i in range(0, 512, 20):
            pen.line((i, 0, i, 320), fill="#e1f4f5")
        for j in range(0, 320, 20):
            pen.line((0, j, 512, j), fill="#e1f4f5")
        paper.save(back)
        frame = Image.new("RGBA", (512, 320))
        ImageDraw.Draw(frame).rectangle((0, 300, 511, 319), fill="#24556a")
        frame.save(front)
        show_scene(shell, store)
        add = await wait_for(lambda: dialog_control(shell, ft.FilledTonalButton, key="scene-add"))
        with patch.object(pickers, "pick_files", AsyncMock(return_value=[str(back), str(front)])):
            add.on_click(None)
            field = await wait_for(lambda: dialog_control(shell, ft.Checkbox, key="scene-front"))
        await wait_for(lambda: dialog_control(shell, ft.Image))
        field.on_change(SimpleNamespace(control=SimpleNamespace(value=True)))
        await wait_for(lambda: dialog_control(shell, ft.Checkbox, key="scene-front", value=True))
        fit = dialog_control(shell, ft.Dropdown, key="scene-fit-cover")
        fit.on_select(SimpleNamespace(control=SimpleNamespace(value="stretch")))
        await wait_for(lambda: dialog_control(shell, ft.Dropdown, key="scene-fit-stretch"))
        board = dialog_control(shell, ft.GestureDetector, key="scene-pan")
        board.on_pan_update(SimpleNamespace(local_delta=ft.Offset(0, -10)))
        await asyncio.sleep(.08)
        await capture(shell, "scene-editor" if editor else "scene-viewer")
        dialog_control(shell, ft.FilledButton, key="scene-apply").on_click(None)
        await wait_for(lambda: reference(False) and reference(True))
        scene = shell.scenery.layout
        assert len(scene.layers) == 2 and scene.layers[-1].front and scene.layers[-1].y < 0
        assert store.player is player
        if player.paused:
            assert abs((store.time if editor else store.playhead) - before) < .001
        if not editor:
            dest = Path(folder, "picture.png")
            still = await store.picture()
            with patch.object(shell, "_export_file", AsyncMock(return_value=dest)), patch.object(shell, "saved", AsyncMock()):
                await shell.save_picture()
            assert Image.open(dest).convert("RGBA").tobytes() == scene.prepare(still.size).render(still).tobytes()
        await capture(shell, "composite-editor" if editor else "composite-viewer")
        shell.scenery.layout = Scene()
        await wait_for(lambda: not reference(False) and not reference(True))
    shell.scenery.layout = original
    print("Scene layers: drag, foreground, background and clean removal preserved the player", flush=True)


async def exact_range(shell, *, editor):
    import flet as ft

    def item(kind, name, **kwargs):
        return dialog_control(shell, kind, key="range-" + name, **kwargs)

    store = shell.editor if editor else shell.viewer
    state = store.state
    original = state.play_range
    if store.player.paused:
        await scenery(shell, editor=editor)
    if editor:
        source, at, dirty = state.animation, store.time, state.dirty
    (shell.editing if editor else shell.viewing).on_key("Alt+R")
    slide = await wait_for(lambda: item(ft.RangeSlider, "slider"))
    slide.on_change(SimpleNamespace(control=SimpleNamespace(start_value=.1, end_value=.35)))
    await wait_for(lambda: item(ft.TextField, "high", value="0.35"))
    unit = dialog_control(shell, ft.SegmentedButton)
    unit.on_change(SimpleNamespace(control=SimpleNamespace(selected=["True"])))
    low = await wait_for(lambda: dialog_control(shell, ft.TextField, label="起点 (帧)"))
    low.on_change(SimpleNamespace(control=SimpleNamespace(value="-1")))
    await wait_for(lambda: item(ft.FilledButton, "apply", disabled=True))
    item(ft.TextField, "low").on_change(SimpleNamespace(control=SimpleNamespace(value="2")))
    await wait_for(lambda: item(ft.FilledButton, "apply", disabled=False))
    if editor:
        item(ft.Checkbox, "copy").on_change(SimpleNamespace(control=SimpleNamespace(value=True)))
        target = (await wait_for(lambda: item(ft.TextField, "name"))).value
        await capture(shell, "trim")
    # A compact form can remount its footer after the optional voice row appears.
    submit = await wait_for(lambda: item(ft.FilledButton, "apply", disabled=False))
    await submit.on_click(None)
    await store.player.flush()
    if editor:
        assert state.animation == target and target in store.doc.animations()
        assert abs(store.duration - (.35 - 2 / store.frame_rate)) < 1e-7
        if state.kind == "live2d":
            assert store.doc.session.sound(target)
        store.undo()
        assert target not in store.doc.animations() and state.dirty == dirty
        assert state.animation == source and store.time == at and state.play_range == original
        store.redo()
        assert state.animation == target
        store.undo()
        assert state.animation == source and store.time == at
    else:
        assert state.play_range == (2 / store.frame_rate, .35)
        if original:
            store.set_range(*original)
        else:
            store.clear_range()
    await store.player.flush()
    print("Extracted an editable clip, verified undo and redo" if editor else "Exact in/out marks by frame", flush=True)
    if not editor:
        from app.studio.camera import Key, Track
        original = store.view
        shot = Track((Key(0., 1.), Key(2., 1.7, -.2, .12)))
        store.cameras = {state.actions[state.action].key: shot}
        shell.viewing.on_key("C")
        await store.player.flush()
        assert state.camera_active and abs(store.view.zoom - shot.at(store.playhead)[0]) < 1e-5
        before = store.view.zoom
        store.zoom(1.1)
        await store.player.flush()
        assert not state.camera_active and abs(store.view.zoom - 1.1 * before) < 1e-5
        store.cameras = {}
        store._show(original)
        print("Viewer follows the action camera until the first manual adjustment", flush=True)


async def performance_table(shell):
    import flet as ft

    from app.core.motion_table import Table
    from app.ui.components.motion_table import export_table
    from app.ui.services import pickers

    store = shell.editor
    live = store.state.kind == "live2d"
    before = store.doc.signature(), store.state.animation, store.time
    with tempfile.TemporaryDirectory() as folder:
        sample = Path(folder) / "Rehearsal.csv"
        rows = ("time_ms,headYaw,eyeBlinkLeft,eyeBlinkRight,jawOpen\n100,-6,0,0,0\n450,,1,1,.9\n1100,14,0,0,.1" if live else
                "time_ms,rotation:head\n100,-6\n450,\n1100,14")
        sample.write_text(rows, encoding="utf-8-sig")
        with patch.object(pickers, "pick_files", AsyncMock(return_value=[str(sample)])):
            await shell.editing.import_motion()
        button = await wait_for(lambda: dialog_control(shell, ft.FilledButton, key="table-try"))
        await capture(shell, "capture-table")
        await button.on_click(None)
        slider = await wait_for(lambda: dialog_control(shell, ft.Slider, key="remap-time"))
        slider.on_change(SimpleNamespace(control=SimpleNamespace(value=.5)))
        await wait_for(lambda: dialog_control(shell, ft.Image, key="pose-sample"))
        if live:
            view = dialog_control(shell, ft.InteractiveViewer, key="pose-magnifier")
            await dialog_control(shell, ft.GestureDetector, key="pose-focus").on_double_tap_down(SimpleNamespace(
                local_position=SimpleNamespace(x=view.width * .5, y=view.height * .25)))
            assert (await view.get_transform()).scale > 2
        await capture(shell, "capture-preview")
        await dialog_control(shell, ft.FilledButton, key="remap-apply").on_click(None)
        await store.player.flush()
        assert store.state.animation == "Rehearsal", store.state.animation
        dest = Path(folder) / "Reexport.csv"
        await export_table(shell)
        save = await wait_for(lambda: dialog_control(shell, ft.FilledButton, key="table-save"))
        await capture(shell, "capture-export")
        with patch.object(pickers, "pick_save", AsyncMock(return_value=str(dest))):
            await save.on_click(None)
        data = Table.read(dest)
        key = "Parameter:ParamAngleX" if live else "rotation:head"
        assert abs(data.channels[key][-1] - 14.) < .0001, data.channels
        if live:
            assert min(data.channels["Parameter:ParamEyeLOpen"]) < 1e-5
            assert abs(store.doc.session.pose_at("Rehearsal", .35)["ParamEyeLOpen"]) < 1e-5
        assert data.clock(data.fps)[-1] == 1.
        store.undo()
        await store.player.flush()
        assert (store.doc.signature(), store.state.animation, store.time) == before
    print("Offline performance table, missing sample, mapped preview, re-export and one-step undo", flush=True)


async def remap(shell):
    import flet as ft

    from app.core.motion_edit import Timing
    from app.core.motion_files import Clip
    from app.ui.components.motion_dialog import show_import

    store = shell.editor
    doc = store.doc
    live = store.state.kind == "live2d"
    name, time, before = store.state.animation, store.time, doc.signature()
    if live:
        raw = {"bones": {"head": {"rotate": [{"value": -15.}, {"time": 1., "value": 15.}]}}}
        target = "ParamAngleX"
    else:
        raw = {"Meta": {"Duration": 1., "Fps": 25.}, "Curves": [
            {"Target": "Parameter", "Id": "AngleX", "Segments": [0, -15., 0, 1, 15.]}]}
        target = "head"
    clip = Clip("Remap", "4.2" if live else "live2d", raw, Timing(1., 25., False), {})
    show_import(shell, (clip,))
    (await wait_for(lambda: dialog_control(shell, ft.TextButton, key="remap-open"))).on_click(None)
    dropdown = await wait_for(lambda: dialog_control(shell, ft.Dropdown, key="remap-to-0--"))
    key = next(o.key for o in dropdown.options if o.text == target)
    dropdown.on_select(SimpleNamespace(control=SimpleNamespace(value=key)))
    await wait_for(lambda: dialog_control(shell, ft.Dropdown, key=f"remap-to-0-{key}"))
    slider = dialog_control(shell, ft.Slider, key="remap-time")
    slider.on_change(SimpleNamespace(control=SimpleNamespace(value=.8)))
    await wait_for(lambda: dialog_control(shell, ft.Image, key="pose-sample"))
    await capture(shell, "remap")
    await dialog_control(shell, ft.FilledButton, key="remap-apply").on_click(None)
    await store.player.flush()
    assert store.state.animation == "Remap", store.state.animation
    track = doc.curve_track(target if live else (target, "rotate"))
    sample = doc.values(store.state.animation, track, .8)
    assert abs(sample["value" if live else "angle"] - 9.) < 1e-5, sample
    store.undo()
    await store.player.flush()
    assert doc.signature() == before and store.state.animation == name and store.time == time
    print("Previewed a cross-engine channel transfer, sampled the target and undid the import", flush=True)


async def onions(shell):
    import flet as ft
    from pages import walk

    def ghost():
        return next((c for c in walk(shell.page.views[0]) if c.key == "onion-skin"), None)

    store = shell.editor
    g, player = store.guides, store.player
    at = store.time

    async def paused_frames():
        # On Linux software GL, two successive renders of the same paused
        # Spine pose can alternate by one RGB level. Compare both buffers
        # byte for byte, allowing either to have been displayed first.
        return {(await player.flush()).image().tobytes() for _ in range(2)}

    original = await paused_frames()
    shell.editing.on_key("Shift+O")
    first = await wait_for(ghost)
    data = first.src
    with_frames = tuple(store.onion.frames)
    assert len(with_frames) == 2
    assert await paused_frames() == original
    await capture(shell, "onion")
    shell.editing.on_key("G")
    dropdown = await wait_for(lambda: dialog_control(shell, ft.Dropdown, key="onion-style"))
    dropdown.on_select(SimpleNamespace(control=SimpleNamespace(value="tint")))
    await wait_for(lambda: ghost() and ghost().src != data)
    assert tuple(store.onion.frames) == with_frames
    shell.dismiss_dialog()
    store.time = at + .01
    store.show_pose()
    store.time = at + .02
    store.show_pose()
    await wait_for(lambda: len(store.onion.frames) == 4 and ghost())
    store.time = at
    store.show_pose()
    await wait_for(lambda: ghost() and list(store.onion.frames)[-1] == with_frames[-1])
    shell.editing.on_key("Shift+O")
    await wait_for(lambda: not ghost() and not store.onion.frames)
    assert not g.onion and player is store.player and store.time == at
    print("Onion skin: two neighbors, cached tint change and debounced scrub without changing the pose", flush=True)


async def pose_library(shell):
    import flet as ft

    store = shell.editor
    at, before = store.time, store.doc.signature()
    held = store.doc.active_values() if hasattr(store.doc, "active_values") else None

    def input_(value):
        return SimpleNamespace(control=SimpleNamespace(value=value))

    shell.editing.on_key("P")
    await wait_for(lambda: dialog_control(shell, ft.Image, key="pose-sample"))
    field = dialog_control(shell, ft.TextField, key="pose-name")
    field.on_change(input_("Study"))
    add = await wait_for(lambda: dialog_control(shell, ft.FilledTonalButton, key="pose-add", disabled=False))
    add.on_click(None)
    await wait_for(lambda: dialog_control(shell, ft.Dropdown, key="pose-choice-0"))
    dialog_control(shell, ft.TextButton, key="pose-save").on_click(None)
    await asyncio.sleep(.16)
    shell.editing.on_key("P")
    combo = await wait_for(lambda: dialog_control(shell, ft.Dropdown, key="pose-choice--1"))
    assert any(item.text == "Study" for item in combo.options)
    combo.on_select(input_("-2"))
    await wait_for(lambda: dialog_control(shell, ft.Dropdown, key="pose-choice--2"))
    dialog_control(shell, ft.Slider, key="pose-weight").on_change(input_(.7))
    await wait_for(lambda: dialog_control(shell, ft.Slider, key="pose-weight", value=.7))
    dialog_control(shell, ft.TextField, key="pose-length").on_change(input_("3"))
    await wait_for(lambda: dialog_control(shell, ft.Dropdown, key="pose-start--1"))
    if overwrite := dialog_control(shell, ft.Checkbox, key="pose-overwrite"):
        overwrite.on_change(input_(True))
    await wait_for(lambda: dialog_control(shell, ft.Image, key="pose-sample"))
    write = await wait_for(lambda: dialog_control(shell, ft.FilledButton, key="pose-write", disabled=False))
    assert store.doc.signature() == before
    await capture(shell, "pose-library")
    write.on_click(None)
    await store.player.flush()
    assert store.time > at and before != store.doc.signature()
    store.undo()
    await store.player.flush()
    assert store.doc.signature() == before and store.time == at
    if held is not None:
        assert store.doc.active_values() == held
    print("Captured and reopened a pose library, previewed a blend and wrote a reversible multi-track transition", flush=True)


async def motion_tools(shell):
    """Render real multi-track, event and timing forms for the current model."""
    import flet as ft

    store = shell.editor
    for key, kind, target in (("D", ft.TextField, "搜索轨道"), ("E", ft.TextField, "时间（秒）"), ("Mod+T", ft.TextField, "FPS")):
        shell.editing.on_key(key)
        await wait_for(lambda kind=kind, target=target: dialog_control(shell, kind, label=target))
        if key == "D":
            await capture(shell, "tracks")
        shell.dismiss_dialog()
        await asyncio.sleep(.12)
    assert store.state.animation
    print("Keyframe overview, motion events and timing settings", flush=True)
    await comparison(shell, editor=True)
    await camera_keys(shell)
    await pose_library(shell)
    await onions(shell)
    await remap(shell)
    await performance_table(shell)


async def camera_keys(shell):
    """Check dialog changes are provisional and the shortcut records the exact displayed view."""
    import flet as ft

    store = shell.editor
    view, at, dirty = store.view, store.time, store.state.dirty
    shell.editing.on_key("Shift+C")
    assert store.camera.track().key(at).view == (view.zoom, view.x, view.y)
    for cancel in (True, False):
        shell.editing.on_key("C")
        field = await wait_for(lambda: dialog_control(shell, ft.TextField, label="缩放（%）"))
        field.on_change(SimpleNamespace(control=SimpleNamespace(value="0")))
        await wait_for(lambda: dialog_control(shell, ft.FilledButton, key="camera-apply", disabled=True))
        dialog_control(shell, ft.TextField, label="缩放（%）").on_change(SimpleNamespace(control=SimpleNamespace(value="155")))
        button = await wait_for(lambda: dialog_control(shell, ft.FilledButton, key="camera-apply", disabled=False))
        await store.player.flush()
        assert store.view.zoom == 1.55
        if cancel:
            if shell.state.layout.compact:
                pan = await wait_for(lambda: dialog_control(shell, ft.GestureDetector, key="camera-pan"))
                pan.on_pan_update(SimpleNamespace(local_delta=SimpleNamespace(x=3., y=16.)))
                await wait_for(lambda: store.view.x != view.x)
                await wait_for(lambda: dialog_control(shell, ft.Image))
            await capture(shell, "camera")
            dialog_control(shell, ft.TextButton, content="取消").on_click(None)
        else:
            button.on_click(None)
        await asyncio.sleep(.14)
        if cancel:
            assert store.view == view
        else:
            assert store.camera.track().key(at).zoom == store.view.zoom == 1.55
            store.undo()
            assert store.view == view
    store.undo()
    await store.player.flush()
    assert not store.camera.track().keys and store.time == at and store.state.dirty == dirty
    print("Camera key, invalid draft, preview, cancel, apply and undo", flush=True)


async def comparison(shell, *, editor):
    import flet as ft
    from pages import walk

    store = shell.editor if editor else shell.viewer
    commands = shell.editing if editor else shell.viewing
    player = store.player
    player.pause()
    await player.flush()
    clock = store.time if editor else store.playhead
    commands.on_key("Shift+G")
    g = store.guides
    pinned = await wait_for(lambda: g.paper)
    assert g.visible and pinned.data.startswith(b"\x89PNG")
    commands.on_key("G")
    grid = await wait_for(lambda: dialog_control(shell, ft.Dropdown, label="构图辅助"))
    grid.on_select(SimpleNamespace(control=SimpleNamespace(value="thirds")))
    if editor:
        button = await wait_for(lambda: dialog_control(shell, ft.TextButton, content="参考上一帧"))
        await button.on_click(None)
        assert g.paper is not pinned
    toggle = await wait_for(lambda: dialog_control(shell, ft.Checkbox, label="左右对照"))
    toggle.on_change(SimpleNamespace(control=SimpleNamespace(value=True)))
    await wait_for(lambda: g.split and g.grid == "thirds")
    shell.dismiss_dialog()

    def overlay():
        return next((c for c in walk(shell.page.views[0]) if isinstance(c, ft.Image) and c.key == "ref"), None)

    await wait_for(overlay)
    control = await wait_for(lambda: next((c for c in walk(shell.page.views[0]) if isinstance(c, ft.GestureDetector)
                             and c.key == "reference-divider" and c.on_horizontal_drag_update), None))
    control.on_horizontal_drag_update(SimpleNamespace(local_delta=ft.Offset(20, 0)))
    assert g.divider > .5
    old, width = store.view, overlay().width
    store.zoom(1.2)
    await wait_for(lambda: overlay() and overlay().width > width)
    store._show(old)
    await capture(shell, "comparison" if editor else "wipe")
    commands.on_key("Alt+G")
    await wait_for(lambda: not g.visible and not overlay())
    assert store.player is player
    assert abs(clock - (store.time if editor else store.playhead)) < .00001
    g.clear()
    g.grid, g.split, g.divider = "", False, .5
    print("Reference capture, framing guides, split wipe and camera alignment preserved the cursor", flush=True)


async def batch(shell, folder: Path, *, editor: bool):
    """Drive the real form, decode its second clip and compare it with the preview pixels."""
    import flet as ft
    from PIL import Image

    from app.ui.components.batch_dialog import show_batch
    from app.ui.services import pickers

    def control(kind, **fields):
        return dialog_control(shell, kind, **fields)

    def event(value):
        return SimpleNamespace(control=SimpleNamespace(value=value))

    store = shell.editor if editor else shell.viewer
    before = (store.state.animation, store.time) if editor else (store.state.action, store.playhead)
    show_batch(shell, editor=editor)
    await wait_for(lambda: control(ft.Checkbox))
    if editor:
        extra = control(ft.Checkbox, value=False)
        extra.on_change(None)
    await wait_for(lambda: control(ft.FilledButton, content="导出设置", disabled=False))
    control(ft.FilledButton, content="导出设置").on_click(None)
    fmt = "sheet" if editor else "apng"
    formats = await wait_for(lambda: control(ft.Dropdown, value="gif"))
    formats.on_select(event(fmt))
    await wait_for(lambda: control(ft.Dropdown, value=fmt))
    preview = control(ft.Dropdown, label="试播动作")
    assert len(preview.options) == 2
    preview.on_select(event("1"))
    await wait_for(lambda: control(ft.Dropdown, label="试播动作", value="1"))
    for key, value in (("width:", "128"), ("fps:", "3")):
        control(ft.TextField, key=key).on_blur(event(value))
        await wait_for(lambda key=key, value=value: control(ft.TextField, key=key, value=value))
    if not editor:
        color = control(ft.IconButton, key="export-color")
        color.on_click(None)
        field = await wait_for(lambda: control(ft.TextField, label="十六进制"))
        field.on_submit(event("ACD4FA"))
        await wait_for(lambda: control(ft.TextField, value="#ACD4FA"))
        control(ft.FilledButton, content="使用").on_click(None)
        await wait_for(lambda: control(ft.Dropdown, value="#ACD4FA"))
        control(ft.TextButton, key="export-presets").on_click(None)
        name = await wait_for(lambda: control(ft.TextField, key="profile-name"))
        name.on_change(event("镜头对照"))
        add = await wait_for(lambda: control(ft.TextButton, key="profile-add", disabled=False))
        add.on_click(None)
        await wait_for(lambda: control(ft.Dropdown, key="profile-list"))
        await capture(shell, "profiles")
        control(ft.TextButton, key="profiles-save").on_click(None)
        bg = await wait_for(lambda: control(ft.Dropdown, value="#ACD4FA"))
        bg.on_select(event(" "))
        await wait_for(lambda: control(ft.Dropdown, label="背景", value=" "))
        control(ft.TextField, key="fps:").on_blur(event("21"))
        await wait_for(lambda: control(ft.TextField, key="fps:", value="21"))
        control(ft.TextButton, key="export-presets").on_click(None)
        apply = await wait_for(lambda: control(ft.FilledButton, key="profile-apply", disabled=False))
        apply.on_click(None)
        await wait_for(lambda: control(ft.TextField, key="fps:", value="3"))
        assert control(ft.Dropdown, value="#ACD4FA")
        print("Custom output color and saved delivery profile restored with the batch still selected", flush=True)
    await capture(shell, "batch-" + fmt)
    control(ft.TextButton, content="预览").on_click(None)
    shown = await wait_for(lambda: control(ft.Image, key="first"))
    reference = Image.open(io.BytesIO(shown.src)).convert("RGBA")
    scrub = control(ft.Slider, key="output-scrub")
    last = None
    if scrub:
        scrub.on_change(event(scrub.max))
        still = await wait_for(lambda: control(ft.Image, key=f"output-{int(scrub.max)}"))
        last = Image.open(io.BytesIO(still.src)).convert("RGBA")
        await capture(shell, "review-" + fmt)
    folder.mkdir()
    with patch.object(pickers, "pick_target", AsyncMock(return_value=str(folder))):
        control(ft.FilledButton).on_click(None)
        manifest = await wait_for(lambda: next(folder.glob("*/animations.json"), None))
        await wait_for(lambda: not store.state.busy if editor else store.state.exporting is None)
    after = (store.state.animation, store.time) if editor else (store.state.action, store.playhead)
    assert before == after, (before, after)
    motions = json.loads(manifest.read_text())["animations"]
    assert len(motions) == 2
    result = manifest.parent / motions[1]["path"]
    if editor:
        metadata = json.loads((result / "animation.json").read_text())
        assert len(metadata["frames"]) == motions[1]["frames"]
        rect = metadata["frames"][0]["frame"]
        with Image.open(result / metadata["pages"][0]["image"]) as page:
            x, y = rect["x"], rect["y"]
            actual = page.crop((x, y, x + rect["w"], y + rect["h"]))
        if last:
            rect = metadata["frames"][-1]["frame"]
            with Image.open(result / metadata["pages"][-1]["image"]) as page:
                x, y = rect["x"], rect["y"]
                assert last.tobytes() == page.crop((x, y, x + rect["w"], y + rect["h"])).tobytes()
    else:
        with Image.open(result) as movie:
            assert movie.n_frames == motions[1]["frames"]
            actual = movie.convert("RGBA")
            if last:
                movie.seek(movie.n_frames - 1)
                assert last.tobytes() == movie.convert("RGBA").tobytes()
    assert actual.tobytes() == reference.tobytes(), (actual.size, reference.size)
    print(f"Batch {fmt} preserved the playhead and matched the selected motion preview", flush=True)
    await sequence(shell, editor, folder)
    await cast_test(shell, folder, editor=editor)


def arrangement_control(shell, kind, **fields):
    """Find a control in the actual arrangement page, excluding the player below it."""
    import flet as ft
    from pages import walk

    if shell.state.destination != "arrange":
        return None
    root = next((c for c in walk(shell.page.views[0]) if isinstance(c, ft.Container) and c.key == "arrangement"), None)
    return next((c for c in walk(root) if isinstance(c, kind)
                 and all(getattr(c, key, None) == value for key, value in fields.items())), None)


async def cast_test(shell, folder: Path, *, editor):
    """Exercise both stages, rebind a recipe and decode the chosen cast frame."""
    import flet as ft
    import flet_anim as anim
    from PIL import Image

    from app.core.models import LIVE2D, SPINE
    from app.ui.components import cast_dialog
    from app.ui.services import pickers

    def item(kind, key, **props):
        return dialog_control(shell, kind, key=key, **props) or arrangement_control(shell, kind, key=key, **props)

    def event(value):
        return SimpleNamespace(control=SimpleNamespace(value=value))

    store = shell.editor if editor else shell.viewer
    state = store.state
    before = (state.animation, store.time, state.dirty) if editor else (state.action, store.playhead)
    extra = ROOT / ".models/spine/3.8/spineboy/spineboy-pro.json"
    both = editor and state.kind == LIVE2D and extra.is_file() and anim.available(SPINE, family="3.8")
    shell.casts.clear()
    cast_dialog.show_cast(shell, editor=editor)
    await wait_for(lambda: item(ft.Image, "cast-picture"))
    if both:
        with patch.object(pickers, "pick_source", AsyncMock(return_value=str(extra))):
            item(ft.IconButton, "cast-add").on_click(None)
            await wait_for(lambda: item(ft.Dropdown, "cast-motion-1"))
    else:
        item(ft.IconButton, "cast-copy").on_click(None)
        await wait_for(lambda: item(ft.Dropdown, "cast-motion-1"))
        item(ft.TextButton, "cast-arrange").on_click(None)
    item(ft.Checkbox, "cast-mirror").on_change(event(True))
    await wait_for(lambda: item(ft.Checkbox, "cast-mirror", value=True))
    item(ft.IconButton, "cast-undo").on_click(None)
    await wait_for(lambda: item(ft.Checkbox, "cast-mirror", value=False))
    item(ft.IconButton, "cast-redo").on_click(None)
    await wait_for(lambda: item(ft.Checkbox, "cast-mirror", value=True))
    item(ft.Slider, "cast-time").on_change(event(.2))
    await wait_for(lambda: item(ft.Slider, "cast-time", value=.2))
    item(ft.SegmentedButton, "cast-tab").on_change(SimpleNamespace(control=SimpleNamespace(selected=["place"])))
    button = await wait_for(lambda: item(ft.IconButton, "cast-key", disabled=False))
    button.on_click(None)
    await wait_for(lambda: item(ft.IconButton, "cast-key", disabled=True))
    pan = item(ft.GestureDetector, "cast-drag")
    pan.on_pan_start(None)
    pan.on_pan_update(SimpleNamespace(local_delta=SimpleNamespace(x=10, y=-5)))
    await wait_for(lambda: arrangement_control(shell, ft.ProgressRing) is None)
    await capture(shell, "cast" if editor else "cast-view")
    if editor:
        # Force a fresh association. No file path from the preset can open a model.
        recipe = folder / "pair.cast.json"
        with patch.object(pickers, "pick_save", AsyncMock(return_value=str(recipe))):
            item(ft.IconButton, "cast-write").on_click(None)
            await wait_for(recipe.is_file)
        data = json.loads(recipe.read_text())
        keys = data["layers"][1]["keys"]
        assert len(keys) == 2 and keys[1][1] > keys[0][1] and keys[1][2] < 0 and str(extra) not in str(data)
        item(ft.IconButton, "arrange-back").on_click(None)
        assert shell.state.destination == "editor", "A save notification swallowed Back"
        await asyncio.sleep(.35)
        assert shell.casts
        shell.casts.clear()  # explicitly request a fresh association for the file test
        cast_dialog.show_cast(shell, editor=True)
        await wait_for(lambda: item(ft.Dropdown, "cast-motion-0"))
        with (patch.object(pickers, "pick_files", AsyncMock(return_value=[str(recipe)])),
              patch.object(pickers, "pick_source", AsyncMock(return_value=str(extra))) as asked):
            item(ft.IconButton, "cast-read").on_click(None)
            await wait_for(lambda: item(ft.Slider, "cast-time", value=0.) and
                           len(item(ft.Dropdown, "cast-selected").options) == 2)
            assert asked.await_count == int(both)
        item(ft.FilledButton, "cast-export").on_click(None)
        await wait_for(lambda: dialog_control(shell, ft.Dropdown, value="apng"))
    else:
        item(ft.IconButton, "cast-png").on_click(None)
    await wait_for(lambda: item(ft.IconButton, "cast-back"))
    for key, value in ([("width:", "192"), ("fps:", "16"), ("end:", "0.25")] if editor else [("width:", "192")]):
        item(ft.TextField, key).on_blur(event(value))
        await wait_for(lambda key=key, value=value: item(ft.TextField, key, value=value))
    preview = dialog_control(shell, ft.TextButton, content="预览")
    assert not preview.disabled
    preview.on_click(None)
    shown = await wait_for(lambda: item(ft.Image, "first"))
    if editor:
        item(ft.Slider, "output-scrub").on_change(event(2))
        shown = await wait_for(lambda: item(ft.Image, "output-2"))
    reference = Image.open(io.BytesIO(shown.src)).convert("RGBA")
    target = folder / ("pair.apng" if editor else "pair.png")
    with patch.object(pickers, "pick_save", AsyncMock(return_value=str(target))):
        dialog_control(shell, ft.FilledButton).on_click(None)
        await wait_for(target.is_file)
        await wait_for(lambda: not state.busy if editor else state.exporting is None)
    with Image.open(target) as saved:
        if editor:
            assert saved.n_frames == 4
            saved.seek(2)
        frame = saved.convert("RGBA")
        assert frame.size == (192, 108) and frame.tobytes() == reference.tobytes()
    assert frame.crop((0, 0, 96, 108)).getbbox() and frame.crop((96, 0, 192, 108)).getbbox()
    shell.go_back()
    assert shell.state.destination == ("editor" if editor else "viewer")
    after = (state.animation, store.time, state.dirty) if editor else (state.action, store.playhead)
    assert before == after, (before, after)
    print(f"Stage {'Live2D + Spine' if both else state.kind} matched decoded {target.suffix}", flush=True)


async def sequence(shell, editor, folder):
    """Compose an overlapping reverse take, sample it through the dialog and check the delivered APNG."""
    import flet as ft
    from PIL import Image

    from app.core.animation_render import ExportOptions
    from app.ui.components.batch_dialog import show_batch
    from app.ui.services import pickers

    store = shell.editor if editor else shell.viewer
    before = (store.state.animation, store.time, store.state.dirty) if editor else (store.state.action, store.playhead)
    if not editor:
        playlist = store.state.playlist
        store.state.playlist = ()
    show_batch(shell, editor=editor, sequence=True)
    if not editor:
        store.state.playlist = playlist

    def item(kind, key, **props):
        return dialog_control(shell, kind, key=key, **props) or arrangement_control(shell, kind, key=key, **props)

    def event(value):
        return SimpleNamespace(control=SimpleNamespace(value=value))

    trim = await wait_for(lambda: item(ft.RangeSlider, "trim-take-0"))
    await wait_for(lambda: item(ft.Image, "sequence-picture"))
    end = min(.5, trim.max)
    trim.on_change_end(SimpleNamespace(control=SimpleNamespace(start_value=0., end_value=end)))
    await wait_for(lambda: item(ft.RangeSlider, "trim-take-0", end_value=end, start_value=0.))
    item(ft.IconButton, "take-copy").on_click(None)
    await wait_for(lambda: item(ft.Dropdown, "take-transition-1"))
    item(ft.Checkbox, "take-reverse").on_change(event(True))
    await wait_for(lambda: item(ft.Checkbox, "take-reverse", value=True))
    item(ft.Dropdown, "take-transition-1").on_select(event("dissolve"))
    overlap = await wait_for(lambda: item(ft.TextField, "take-1-overlap"))
    overlap.on_change(event("2"))
    await wait_for(lambda: item(ft.FilledButton, "take-settings", disabled=True))
    item(ft.TextField, "take-1-overlap").on_change(event("0.125"))
    button = await wait_for(lambda: item(ft.FilledButton, "take-settings", disabled=False))
    await wait_for(lambda: item(ft.Image, "sequence-picture") and arrangement_control(shell, ft.ProgressRing) is None)
    await capture(shell, "montage" if editor else "montage-view")
    button.on_click(None)
    formats = await wait_for(lambda: dialog_control(shell, ft.Dropdown, value="gif"))
    formats.on_select(event("apng"))
    await wait_for(lambda: dialog_control(shell, ft.Dropdown, value="apng"))
    for key, value in (("width:", "120"), ("fps:", "10")):
        item(ft.TextField, key).on_blur(event(value))
        await wait_for(lambda key=key, value=value: item(ft.TextField, key, value=value))
    dialog_control(shell, ft.TextButton, content="预览").on_click(None)
    shown = await wait_for(lambda: item(ft.Image, "first"))
    reference = Image.open(io.BytesIO(shown.src)).convert("RGBA")
    scrub = item(ft.Slider, "output-scrub")
    middle = round(scrub.max / 2)
    scrub.on_change(event(middle))
    shown = await wait_for(lambda: item(ft.Image, f"output-{middle}"))
    blend = Image.open(io.BytesIO(shown.src)).convert("RGBA")
    target = folder / "montage.apng"
    with patch.object(pickers, "pick_save", AsyncMock(return_value=str(target))):
        dialog_control(shell, ft.FilledButton).on_click(None)
        await wait_for(target.is_file)
        await wait_for(lambda: not store.state.busy if editor else store.state.exporting is None)
    assert store.reel_data["format"] == "Fuwamado.Montage" and store.reel_data["takes"][1]["reverse"]
    with Image.open(target) as frames:
        assert frames.convert("RGBA").tobytes() == reference.tobytes()
        assert frames.n_frames == ExportOptions("apng", fps=10, end=2 * end - .125, speed=store.state.speed).frames
        frames.seek(middle)
        assert frames.convert("RGBA").tobytes() == blend.tobytes()
    shell.go_back()
    assert shell.state.destination == ("editor" if editor else "viewer")
    after = (store.state.animation, store.time, store.state.dirty) if editor else (store.state.action, store.playhead)
    assert before == after
    print("Trim, duplicate, reverse, dissolve and sequence export matched the preview", flush=True)


def run(folder: Path, compact: bool, model, kind, check):
    os.environ.update(FUWAMADO_DATA_DIR=str(folder / "data"), FUWAMADO_TEMP_DIR=str(folder / "temp"))
    sys.path.insert(0, str(ROOT / "scripts/tests"))
    from isolation import isolate

    isolate()
    import flet_anim as anim

    from app import bootstrap
    from app.ui.app import mount

    if not model.is_file() or not anim.available(kind):
        raise SystemExit(f"Requires {model} and an installed {kind} runtime. See docs/development.md.")
    passed = False
    errors = []

    class PlayerErrors(logging.Handler):
        def emit(self, record):
            if "player error in " in record.getMessage().lower():
                errors.append(record.getMessage())

    def unexpected(loop, context):
        errors.append(context.get("exception") or context.get("message"))
        loop.default_exception_handler(context)

    async def main(page):
        nonlocal passed
        asyncio.get_running_loop().set_exception_handler(unexpected)
        size = (420, 740) if compact else (1140, 805)
        page.enable_screenshots = bool(os.environ.get("FUWAMADO_SHOTS"))
        page.padding = 0
        page.window.width, page.window.height = size
        page.update()
        await asyncio.to_thread(bootstrap.prepare)
        shell = mount(page, size=size, theme_override="light", language_override="zh")
        log = logging.getLogger("app.ui.stores")
        trap = PlayerErrors(logging.WARNING)
        log.addHandler(trap)
        try:
            await shell.start()
            async with asyncio.timeout(110):
                await check(shell, folder)
            passed = True
        except Exception:
            traceback.print_exc()
        finally:
            await shell.editor.close_model()
            await shell.close()
            log.removeHandler(trap)

    anim.run_desktop(main)
    return passed and not errors



def exercise(description, model, kind, check):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--compact", action="store_true")
    with tempfile.TemporaryDirectory(prefix=f"fuwamado-{kind}-check-") as directory:
        sys.exit(0 if run(Path(directory), parser.parse_args().compact, model, kind, check) else 1)
