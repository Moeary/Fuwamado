"""Exercise the actual desktop stage, controls and encoder with a local Haru model.

Run by itself. An obscured Flet window may stop acknowledging new frames.
Only the native file picker is replaced. All writes go to a private test folder.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from check_stage import (
    ROOT,
    batch,
    capture,
    clicks,
    dialog_control,
    exact_range,
    exercise,
    focus,
    motion_tools,
    palette,
    ready,
    record_drag,
    wait_for,
)

HARU = ROOT / ".models/live2d/Haru/Haru.model3.json"


async def color_test(shell, *, editor=True):
    import flet as ft

    from app.ui.components.live_colors import show_colors

    store = shell.editor if editor else shell.viewer
    doc = store.doc if editor else None
    original = (doc.signature(), doc.bake_context(), store.time, store.view) if doc else None
    for apply in (False, True) if editor else (False,):
        show_colors(shell, editor=editor)
        await wait_for(lambda: dialog_control(shell, ft.Slider, key="grade-0"))
        if doc and store.duration:
            toggle = dialog_control(shell, ft.SegmentedButton, selected=["False"])
            toggle.on_change(SimpleNamespace(control=SimpleNamespace(selected=["True"])))
            time = await wait_for(lambda: dialog_control(shell, ft.Slider, key="grade-time"))
            if not apply:
                time.on_change(SimpleNamespace(control=SimpleNamespace(value=store.duration / 2)))
                await wait_for(lambda: dialog_control(shell, ft.Slider, key="grade-time", value=store.duration / 2))
        red = dialog_control(shell, ft.Slider, key="grade-0")
        red.on_change(SimpleNamespace(control=SimpleNamespace(value=42)))
        await wait_for(lambda: dialog_control(shell, ft.Slider, key="grade-0", value=42))
        await store.player.flush()
        if shell.state.layout.compact:
            await wait_for(lambda: dialog_control(shell, ft.Image, key="grade-preview"))
        if not apply:
            await capture(shell, "colors" if doc else "view-colors")
            dialog_control(shell, ft.TextButton, key="grade-cancel").on_click(None)
        else:
            dialog_control(shell, ft.FilledButton, key="grade-save").on_click(None)
            assert doc.color_tracks(store.state.animation) if store.duration else doc.colors
            store.undo()
        await store.player.flush()
        if doc:
            assert original == (doc.signature(), doc.bake_context(), store.time, store.view)
        else:
            assert not store.colors
    print("Checked reversible on-stage color grading", flush=True)


async def setup_test(shell):
    import flet as ft

    from app.ui.components.live_setup_dialog import show_setup

    store, doc = shell.editor, shell.editor.doc
    before = doc.signature(), doc.bake_context(), store.time, store.view
    show_setup(shell)
    toggle = await wait_for(lambda: dialog_control(shell, ft.Checkbox, key="choose:ParamEyeROpen"))
    toggle.on_change(None)
    await wait_for(lambda: dialog_control(shell, ft.Checkbox, key="choose:ParamEyeROpen", value=False))
    for tab, following in (("EyeBlink", "HitAreas"), ("HitAreas", "Pose"), ("Pose", "LipSync")):
        await dialog_control(shell, ft.TextButton, key="setup-test").on_click(None)
        first = await wait_for(lambda: dialog_control(shell, ft.Image, key="setup-sample:0"))
        if tab != "HitAreas":
            second = await wait_for(lambda: dialog_control(shell, ft.Image, key="setup-sample:1"))
            assert first.src != second.src
        await capture(shell, f"setup-{tab}")
        assert before == (doc.signature(), doc.bake_context(), store.time, store.view)
        dialog_control(shell, ft.Dropdown, key="setup-tab:" + tab).on_select(SimpleNamespace(control=SimpleNamespace(value=following)))
        await wait_for(lambda name=following: dialog_control(shell, ft.Dropdown, key="setup-tab:" + name))
    dialog_control(shell, ft.FilledButton, key="setup-apply").on_click(None)
    await store.player.flush()
    assert doc.session.effect_groups["EyeBlink"] == ("ParamEyeLOpen",)
    assert before[1:] == (doc.bake_context(), store.time, store.view)
    await wait_for(lambda: store.player.state.get("expression") == "F05")
    assert doc.runtime_model != doc.session.model_path
    store.undo()
    await store.player.flush()
    await wait_for(lambda: store.player.state.get("expression") == "F05")
    assert doc.runtime_model == doc.session.model_path
    assert before == (doc.signature(), doc.bake_context(), store.time, store.view)
    print("Changed eye group, inspected hit areas and pose switches, restored live expression and parameters on undo", flush=True)


async def mix_test(shell):
    import flet as ft
    from PIL import Image

    from app.ui.components.live_mix_dialog import show_live_mix

    store, doc = shell.editor, shell.editor.doc
    before = doc.signature(), doc.bake_context(), store.state.animation, store.time, store.state.play_range
    show_live_mix(shell)

    def button(key, kind=ft.TextButton):
        return dialog_control(shell, kind, key="mix-" + key)

    add = await wait_for(lambda: button("add-motion"))
    add.on_click(None)
    await wait_for(lambda: button("weight", ft.Slider))
    button("add-blink").on_click(None)
    await wait_for(lambda: button("index-1", ft.Dropdown))
    button("add-gaze").on_click(None)
    aim = await wait_for(lambda: button("aim", ft.GestureDetector))
    aim.on_tap_up(SimpleNamespace(local_position=SimpleNamespace(x=53., y=36.)))
    await wait_for(lambda: dialog_control(shell, ft.ProgressBar) is None and button("image", ft.Image))
    assert Image.open(io.BytesIO(button("image", ft.Image).src)).getbbox()
    await capture(shell, "mix")
    button("loop", ft.IconButton).on_click(None)
    await wait_for(lambda: (image := button("image", ft.Image)) and Image.open(io.BytesIO(image.src)).n_frames > 1)
    await button("sample").on_click(None)
    apply = await wait_for(lambda: (b := button("apply", ft.FilledButton)) and not b.disabled and b)
    assert doc.signature() == before[0]
    apply.on_click(None)
    await store.player.flush()
    assert store.state.animation == "Mixed_1"
    assert "ParamAngleX" in doc.keyed("Mixed_1")
    store.undo()
    await store.player.flush()
    assert before == (doc.signature(), doc.bake_context(), store.state.animation, store.time, store.state.play_range)
    print("Mixed another motion, blink and gaze, rendered a loop and checked undo", flush=True)


async def bake_test(shell):
    import flet as ft

    from app.ui.components.bake_dialog import show_bake

    store, doc = shell.editor, shell.editor.doc
    before = doc.signature(), doc.bake_context(), store.state.animation, store.time, store.state.play_range
    show_bake(shell)
    button = await wait_for(lambda: dialog_control(shell, ft.TextButton, key="bake-run"))
    assert not button.disabled
    await button.on_click(None)
    await wait_for(lambda: dialog_control(shell, ft.Dropdown, key="bake-track"))
    assert doc.signature() == before[0]
    await capture(shell, "baked")
    apply = dialog_control(shell, ft.FilledButton, key="bake-apply")
    assert not apply.disabled
    apply.on_click(None)
    await store.player.flush()
    assert store.state.animation == "Baked_1"
    assert not doc.state.dynamics.active and not doc.active_values()
    assert doc.keyed("Baked_1")
    store.undo()
    await store.player.flush()
    assert before == (doc.signature(), doc.bake_context(), store.state.animation, store.time, store.state.play_range)
    print("Baked a layered Live2D performance and restored the original pose, effects and timeline", flush=True)


async def physics_test(shell):
    import flet as ft
    from PIL import Image

    from app.ui.components.physics_dialog import show_physics

    store, doc = shell.editor, shell.editor.doc
    before = doc.signature()
    seconds = store.time
    show_physics(shell)
    section = await wait_for(lambda: dialog_control(shell, ft.Dropdown, key="rig-tab:Input"))
    section.on_select(SimpleNamespace(control=SimpleNamespace(value="Output")))
    scale = await wait_for(lambda: dialog_control(shell, ft.TextField, tooltip="Scale"))
    scale.on_submit(SimpleNamespace(control=SimpleNamespace(value="-1.35")))
    await wait_for(lambda: dialog_control(shell, ft.TextField, value="-1.35"))
    await dialog_control(shell, ft.TextButton, key="rig-test").on_click(None)
    image = await wait_for(lambda: dialog_control(shell, ft.Image, key="physics-clip"))
    with Image.open(io.BytesIO(image.src)) as clip:
        assert clip.n_frames >= 20, clip.n_frames
    await capture(shell, "physics")
    assert store.time == seconds and doc.signature() == before
    dialog_control(shell, ft.FilledButton, key="rig-apply").on_click(None)
    await store.player.flush()
    assert doc.session.project.physics_edit["PhysicsSettings"][0]["Output"][0]["Scale"] == -1.35
    store.undo()
    await store.player.flush()
    assert store.time == seconds and doc.signature() == before
    print("Physics draft preview, input response, rig hot reload and undo preserved the editor cursor", flush=True)


async def pose_grab(shell):
    from pages import walk

    store, doc = shell.editor, shell.editor.doc
    tool = await wait_for(lambda: next((c for c in walk(shell.page.views[0]) if c.key == "pose-grab"), None))
    tool.on_click(None)
    before = doc.active_values()
    canvas = doc.session.mesh_data["canvas"]
    x, y = doc.stage_point(canvas["width"] * .49, canvas["height"] * .16)
    selected = doc.state.picked
    doc.state.picked = doc.scene().hit_point(doc.canvas_point(x, y))[0]
    doc._show_outlines()
    await focus(shell)
    doc.state.picked = selected
    doc._show_outlines()
    gesture = store.gesture
    gesture.start(x, y, 1)
    gesture.move(x + 5., y - 4., 1, 1.)
    assert doc.posing.drag
    gesture.end(2)
    gesture.start(x, y, 2)
    gesture.end(0)
    assert not doc.posing.drag and doc.active_values() == before
    store.drag_start(x, y)
    assert doc.posing.drag and doc.state.mirrored
    dx, dy = 18., 4.
    store.drag_move(x + dx, y + dy, dx, dy)
    await store.player.flush()
    values = doc.posing.drag.values
    assert values and doc.active_values() == before
    await capture(shell, "pose-grab")
    store.drag_end()
    await store.player.flush()
    assert doc.active_values() == {**before, **values}
    store.undo()
    doc.set_tool("move")
    await store.player.flush()
    assert doc.active_values() == before
    print("Direct Live2D pose drag and undo retained the borrowed pose under a mirrored expression", flush=True)


async def check(shell, folder: Path):
    import flet as ft
    from pages import walk
    from PIL import Image

    from app.ui.components.expression_dialog import show_expression
    from app.ui.components.layer_dialog import show_layers
    from app.ui.icons import AppIcon
    from app.ui.services import pickers
    from app.ui.tokens import Size

    viewer, editor = shell.viewer, shell.editor
    await shell.open_model(HARU)
    await ready(viewer)
    await palette(shell)
    if viewer.player.info.get("reset_dynamics"):
        restore = viewer.dynamics_reset()
        assert restore
        restore()
        await viewer.player.flush()
    else:
        assert viewer.dynamics_reset() is None
    await color_test(shell, editor=False)
    show_layers(shell)
    await wait_for(lambda: dialog_control(shell, ft.Row, key="look:F05"))
    for name in ("F05", "F02"):
        row = dialog_control(shell, ft.Row, key=f"look:{name}")
        row.controls[0].on_change(None)
        await wait_for(lambda name=name: dialog_control(shell, ft.Container, key=f"layer:{name}"))
    await viewer.player.flush()
    assert list(viewer.player.state["expression"]) == ["F05", "F02"]
    await capture(shell, "expressions")
    viewer.save_scheme("layered")
    dialog_control(shell, ft.TextButton, content="取消").on_click(None)
    await viewer.player.flush()
    assert not viewer.player.state.get("expression")
    viewer.apply_scheme(viewer.state.schemes[0])
    assert viewer.current_look() == ("F05", "F02")
    print("Layered expressions, live preview, cancel and named looks", flush=True)
    action = next(a for a in viewer.state.actions if a.key == "TapBody[0]")
    viewer.play_action(action.index)
    for name in ("physics", "auto_blink", "auto_breath"):
        if name in viewer.state.effects:
            viewer.toggle_effect(name)
    viewer.set_speed(0.5)
    await viewer.player.flush()
    viewer.locate(.6)
    shell.viewing.on_key("I")
    viewer.locate(1.65)
    shell.viewing.on_key("O")
    assert viewer.state.play_range == (.6, 1.65)
    await exact_range(shell, editor=False)
    await clicks(shell)
    viewer._set_look({"ParamAngleX": 17.0}, "F05")
    viewer.toggle_mirror()
    await viewer.player.flush()
    viewer.locate(1.25)
    await viewer.player.flush()
    shell.viewing.on_key(".")
    shell.viewing.on_key(".")
    await viewer.player.flush()
    assert viewer.player.paused and abs(viewer.player.current_time - 1.30) < 1e-5
    viewer.locate(1.25)
    # Switch before the renderer has acknowledged the last seek.
    await shell.viewing.edit()
    await ready(editor)
    await palette(shell, editing=True)
    await motion_tools(shell)
    doc = editor.doc
    before = doc.state.dynamics
    show_expression(shell)
    await wait_for(lambda: dialog_control(shell, ft.TextField, value="Face_1"))
    dialog_control(shell, ft.TextButton, content="试用").on_click(None)
    await wait_for(lambda: dialog_control(shell, ft.TextButton, content="还原"))
    await editor.player.flush()
    assert editor.player.state["expression"] == "__draft__"
    await capture(shell, "expression-edit")
    dialog_control(shell, ft.TextButton, content="取消").on_click(None)
    await editor.player.flush()
    assert editor.player.state["expression"] == before.expression
    assert "Face_1" not in doc.state.expressions
    print("Auditioned an exp3 draft and restored the original expression", flush=True)
    assert abs(editor.time - 1.25) < 1e-5 and editor.state.speed == 0.5
    assert doc.state.mirrored and doc.state.dynamics.expression == "F05"
    assert editor.state.play_range == (.6, 1.65)
    await capture(shell, "timeline")
    await color_test(shell)
    await physics_test(shell)
    await setup_test(shell)
    await pose_grab(shell)
    await record_drag(shell)
    await bake_test(shell)
    await mix_test(shell)
    editor.clear_range()
    assert doc.active_values() == {"ParamAngleX": 17.0}
    doc.set_parameter("ParamAngleY", 12.0)
    await editor.player.flush()
    reference = await editor.player.capture()

    def control(kind, **fields):
        dialog = next((d for d in reversed(shell.page._dialogs.controls) if isinstance(d, ft.AlertDialog) and d.open), None)
        return next((c for c in walk(dialog) if isinstance(c, kind)
                     and all(getattr(c, key, None) == value for key, value in fields.items())), None)

    async def preview():
        button = await wait_for(lambda: control(ft.TextButton, content="预览", disabled=False))
        button.on_click(None)
        picture = await wait_for(lambda: control(ft.Image))
        return Image.open(io.BytesIO(picture.src)).convert("RGBA")

    async def submit(output):
        with patch.object(pickers, "pick_save", AsyncMock(return_value=str(output))):
            control(ft.FilledButton).on_click(None)
            await wait_for(lambda: output.is_file() and not editor.state.busy)

    def event(**fields):
        return SimpleNamespace(control=SimpleNamespace(**fields))

    shell.editing.export_pose()
    trim = await wait_for(lambda: control(ft.Checkbox, label="裁去透明边距"))
    trim.on_change(event(value=True))
    await wait_for(lambda: control(ft.Checkbox, label="裁去透明边距", value=True))
    still = await preview()
    board = await wait_for(lambda: control(ft.InteractiveViewer))
    for _ in range(2):
        await control(ft.IconButton, icon=AppIcon.ZOOM_IN).on_click(None)
    transform = await board.get_transform()
    assert abs(transform.scale - 2.25) < 1e-4
    assert (abs(transform.translation_x + board.width * .625) < 1 and
            abs(transform.translation_y + board.height * .625) < 1), (board.width, board.height, transform)
    await board.pan(0, 18)
    assert (await board.get_transform()).translation_y > transform.translation_y
    await control(ft.IconButton, icon=AppIcon.FIT).on_click(None)
    assert (await board.get_transform()).scale == 1
    print("Centered zoom, pan and fit preserved the editor pose", flush=True)
    spot = await wait_for(lambda: control(ft.GestureDetector, key="inspect-point"))
    spot.on_double_tap_down(SimpleNamespace(local_position=SimpleNamespace(
        x=spot.content.width * .5, y=spot.content.height * .125)))
    await wait_for(lambda: control(ft.Image, key="pixel-patch"))
    readout = control(ft.Text, key="pixel-rgba")
    x, y = still.width // 2, still.height // 8
    if max(reference.size) <= 2 * Size.DIALOG_MAX_WIDTH:
        r, g, b, a = still.getpixel((x, y))
        assert readout.value == f"8×  ({x}, {y})\n#{r:02X}{g:02X}{b:02X}  A {a}", readout.value
    await capture(shell, "pixels")
    control(ft.PopupMenuButton, key="pixel-plane").items[1].on_click(None)
    await wait_for(lambda: Image.open(io.BytesIO(control(ft.Image, key="pixel-patch").src)).mode == "L")
    assert control(ft.Text, key="pixel-rgba").value == readout.value
    await control(ft.IconButton, icon=AppIcon.FIT).on_click(None)
    await wait_for(lambda: control(ft.InteractiveViewer))
    print("Pixel lens on original output and alpha-only plane preserved RGBA values", flush=True)
    control(ft.TextButton, content="返回调整").on_click(None)
    await wait_for(lambda: control(ft.Checkbox, label="裁去透明边距", value=True))
    path = folder / "pose.png"
    await submit(path)
    expected = reference.crop(reference.getchannel("A").getbbox())
    with Image.open(path) as saved:
        assert expected.size == saved.size and saved.tobytes() == expected.tobytes()
        if max(saved.size) <= 2 * Size.DIALOG_MAX_WIDTH:  # the dialog reduces larger images
            assert still.tobytes() == saved.tobytes()
    print(f"Trimmed pose {expected.size}, pixel match", flush=True)

    shell.editing.export_animation()
    await wait_for(lambda: control(ft.TextField, key="fps:"))
    if dropdown := control(ft.Dropdown, value="gif"):
        dropdown.on_select(event(value="webp"))
    else:
        control(ft.SegmentedButton).on_change(event(selected={"webp"}))
    lossless = await wait_for(lambda: control(ft.Checkbox, label="无损 WebP"))
    lossless.on_change(event(value=True))
    await wait_for(lambda: control(ft.Checkbox, label="无损 WebP", value=True))
    for key, value in (("width:", "1024"), ("start:", "1.25"), ("end:", "1.445"), ("fps:", "15")):
        control(ft.TextField, key=key).on_blur(event(value=value))
        await wait_for(lambda key=key, value=value: control(ft.TextField, key=key, value=value))
    first = await preview()
    control(ft.TextButton, content="试播").on_click(None)
    sample = await wait_for(lambda: control(ft.Image, key="clip"))
    with Image.open(io.BytesIO(sample.src)) as loop:
        assert loop.n_frames == 6 and loop.width == 640 and loop.info["loop"] == 0
        elapsed = 0
        for index in range(loop.n_frames):
            loop.seek(index)
            loop.load()
            elapsed += loop.info["duration"]
        assert elapsed == 390
    print("Reduced loop preview, six frames in 390 ms", flush=True)
    await control(ft.IconButton, icon=AppIcon.ZOOM_IN).on_click(None)
    path = folder / "clip.webp"
    await submit(path)
    with Image.open(path) as clip:
        assert clip.n_frames == 6 and clip.width == 1024 and clip.mode == "RGBA" and b"VP8L" in path.read_bytes()
        white = Image.new("RGBA", clip.size, "white")
        assert Image.alpha_composite(white, clip).tobytes() == Image.alpha_composite(white, first).tobytes()
        elapsed = 0
        for index in range(clip.n_frames):
            clip.seek(index)
            clip.load()
            elapsed += clip.info["duration"]
        assert elapsed == 390
    print("Lossless WebP, six frames in 390 ms, preview matches first frame", flush=True)
    await batch(shell, folder / "editor_batch", editor=True)
    doc.key_manual()
    assert not doc.active_values()
    await editor.player.flush()
    assert (await editor.player.capture()).tobytes() == reference.tobytes()
    editor.undo()
    assert doc.active_values() == {"ParamAngleX": 17.0, "ParamAngleY": 12.0}
    assert doc.timeline_state()["held"] == ["ParamAngleY"]
    await editor.player.flush()
    assert (await editor.player.capture()).tobytes() == reference.tobytes()
    editor.redo()
    assert not doc.active_values()
    await editor.player.flush()
    assert (await editor.player.capture()).tobytes() == reference.tobytes()
    print("Key, undo and redo preserved the pose and separated preview and held values", flush=True)
    await shell.viewing.look()
    await ready(viewer)
    assert viewer.player.paused and viewer.state.mirrored
    assert abs(viewer.player.current_time - 1.25) < 1e-5
    assert (await viewer.player.get_parameters())["ParamEyeLOpen"] < 0.01
    print("Edited motion, playhead, expression and mirror restored", flush=True)
    viewer.toggle_in_list(viewer.state.action)
    viewer.toggle_in_list(next(a.index for a in viewer.state.actions if a.index != viewer.state.action and a.duration))
    await batch(shell, folder / "viewer_batch", editor=False)
    await check_exported_motion(folder)
    await shell.viewing.edit()
    await ready(editor)
    await voice_dialog(shell, folder)
    await model_channels(shell)


async def model_channels(shell):
    import flet as ft
    from pages import walk

    store, doc = shell.editor, shell.editor.doc
    store.create_animation("Link", 1.)
    doc.select_model_track("EyeBlink")
    shell.show_panel(True)

    def find(kind, key):
        return next((item for item in walk(shell.page.views[0]) if isinstance(item, kind) and item.key == key), None)

    slider = await wait_for(lambda: find(ft.Slider, "track-preview"))
    slider.on_change(SimpleNamespace(control=SimpleNamespace(value=.5)))
    await store.player.flush()
    assert not store.frames()
    slider.on_change_end(SimpleNamespace(control=SimpleNamespace(value=.5)))
    await store.player.flush()
    assert store.frames()[0]["value"] == .5
    await capture(shell, "linked")
    (await wait_for(lambda: find(ft.Container, "modeltrack:Opacity"))).on_click(None)
    slider = await wait_for(lambda: (s := find(ft.Slider, "track-preview")) and s.value == 1. and s)
    slider.on_change(SimpleNamespace(control=SimpleNamespace(value=.42)))
    await store.player.flush()
    assert store.player.state["model_opacity"] == .42
    slider.on_change_end(SimpleNamespace(control=SimpleNamespace(value=.42)))
    await store.player.flush()
    assert store.frames()[0]["value"] == .42
    store.undo()
    await store.player.flush()
    assert store.player.state["model_opacity"] == 1.
    store.undo()
    store.undo()
    assert "Link" not in doc.animations()
    print("Linked model channels, drag preview, keyed opacity and undo", flush=True)


async def voice_dialog(shell, folder):
    import flet as ft
    from test_soundtrack import signal

    from app.core.animation_render import ExportOptions
    from app.live2d import EditorLive2D
    from app.ui.components.voice_dialog import show_voice
    from app.ui.services import pickers

    store = shell.editor
    doc = store.doc
    audio = signal(folder / "test.wav")
    show_voice(shell)
    with patch.object(pickers, "pick_files", AsyncMock(return_value=[str(audio)])):
        button = await wait_for(lambda: dialog_control(shell, ft.OutlinedButton, content="选择配音…"))
        await button.on_click(None)
    await wait_for(lambda: dialog_control(shell, ft.TextField, key="voice:closed"))
    apply = await wait_for(lambda: dialog_control(shell, ft.FilledButton, content="应用", disabled=False))
    await capture(shell, "voice")
    apply.on_click(None)
    name = store.state.animation
    assert name.startswith("Voice") and doc.session.sound(name)
    assert doc.state.parameter == "ParamMouthOpenY"
    await monitor_voice(shell)
    store.locate(.8)
    await store.player.flush()
    opening = (await store.player.get_parameters())[doc.state.parameter]
    assert opening > .65
    model = doc.export_model(folder / "voice")
    player = EditorLive2D(model, width=96, height=128, physics=False, auto_blink=False, auto_breath=False)
    async with player.session() as test:
        await test.frame(0, ("motion", name, 0, False))
        await test.frame(.8)
        assert abs((await test.get_parameters())[doc.state.parameter] - opening) < .01
    options = ExportOptions("apng", 80, 96, fps=6, end=1.5)
    assert await store.export_animation(folder / "voice.apng", options, keep_view=False)
    await exact_range(shell, editor=True)
    store.undo()
    assert name not in doc.session.project.motions
    print("Authored an aligned voice from WAV, checked mouth in the SDK, exported APNG, undid as one step", flush=True)


async def monitor_voice(shell):
    import asyncio
    import os

    import flet as ft
    from pages import walk
    from test_monitor_audio import DUMMY

    from app.core.monitor_audio import find_player

    store = shell.editor
    button = await wait_for(lambda: next((c for c in walk(shell.page.views[0]) if c.key == "audio-preview"), None))
    button.on_click(None)
    toggle = await wait_for(lambda: dialog_control(shell, ft.Switch, key="monitor-toggle"))
    assert not toggle.value
    path = store.doc.session.sound(store.state.animation)
    await wait_for(lambda: dialog_control(shell, ft.Text, value=Path(path).name))
    await capture(shell, "sound")
    if find_player():
        with patch.dict(os.environ, DUMMY):
            try:
                await toggle.on_change(SimpleNamespace(control=SimpleNamespace(value=True)))
                store.locate(.1)
                store.toggle_play()
                await wait_for(lambda: shell.audio.position())
                await asyncio.sleep(.18)
                assert shell.audio.state.enabled and shell.audio.position().path == path
                store.pause()
                assert not shell.audio.position()
            finally:
                await shell.audio.close()
    shell.dismiss_dialog()
    print("Desktop audio panel followed playback and stopped on pause (dummy output)", flush=True)


async def check_exported_motion(folder: Path) -> None:
    """Play a saved model in the SDK, without the editor supplying its pose."""
    from app.live2d import EditorLive2D
    from app.studio.live2d_editor_session import Live2DEditorSession

    session = Live2DEditorSession(HARU)
    try:
        session.create_motion("RoundTrip", 2, False)
        session.set_parameter_tracks("RoundTrip", {
            "ParamAngleX": [{"time": .75, "value": 17}],
            "ParamAngleY": [{"time": 0, "value": 2, "interpolation": "bezier", "bezier": {"value": [.1, 0, .2, 1]}},
                            {"time": 1, "value": 12}],
            "ParamAngleZ": [{"time": 0, "value": -4, "interpolation": "stepped"},
                            {"time": .5, "value": 3}, {"time": 1, "value": 5, "interpolation": "inverse_stepped"},
                            {"time": 1.5, "value": 8}],
        })
        expected = [session.pose_at("RoundTrip", j / 8) for j in range(13)]
        result = session.save_copy(folder / "edited")
    finally:
        session.close()
    reopened = Live2DEditorSession(result["model_path"])
    try:
        keys = reopened.keyframes("RoundTrip[0]", "ParamAngleX")
        assert len(keys) == 1 and keys[0]["time"] == .75
        assert all(reopened.pose_at("RoundTrip[0]", j / 8) == pose for j, pose in enumerate(expected))
    finally:
        reopened.close()

    # Also read a third-party-style one-key file directly, before packaging.
    single = folder / "hold.motion3.json"
    raw = json.dumps({"Version": 3, "Meta": {"Duration": 4, "Fps": 30, "Loop": False},
                      "Curves": [{"Target": "Parameter", "Id": "ParamAngleX", "Segments": [.5, -9]}]}).encode()
    single.write_bytes(raw)
    player = EditorLive2D(result["model_path"], width=200, height=240, physics=False, auto_blink=False, auto_breath=False,
                          extra_motions={"Single": [single]})
    errors = []
    async with player.session() as runtime:
        await runtime.frame(0, ("motion", "RoundTrip", 0, False))
        for j, pose in enumerate(expected):
            if j:
                await runtime.frame(.125)
            actual = await runtime.get_parameters()
            for axis in ("ParamAngleX", "ParamAngleY", "ParamAngleZ"):
                errors.append(abs(pose[axis] - actual[axis]))
                assert errors[-1] < .0001, (j / 8, axis, pose[axis], actual[axis])
        await runtime.frame(0, ("motion", "Single", 0, False))
        await runtime.frame(1.25)
        assert abs((await runtime.get_parameters())["ParamAngleX"] + 9) < .0001
        assert single.read_bytes() == raw
    print(f"Reloaded model and raw single key, 39 SDK samples, maximum error {max(errors):.8f}", flush=True)


if __name__ == "__main__":
    exercise(__doc__, HARU, "live2d", check)
