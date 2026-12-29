"""Exercise a Spine model in the real desktop window, without writing into its source."""
from __future__ import annotations

import asyncio
from pathlib import Path

from check_stage import (
    ROOT,
    batch,
    capture,
    clicks,
    comparison,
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

SPINEBOY = ROOT / ".models/spine/3.8/spineboy/spineboy-pro.json"


async def rig_test(shell):
    import flet as ft

    from app.ui.components.rig_dialog import show_rig

    store, doc = shell.editor, shell.editor.doc
    doc.select("bone", "head")
    await store.player.flush()
    n = len(doc.session.document["bones"])
    before = doc.signature(), store.time, store.state.play_range
    for save in (False, True):
        show_rig(shell)
        button = await wait_for(lambda: dialog_control(shell, ft.TextButton, key="rig-try"))
        button.on_click(None)
        await store.player.flush()
        assert len(store.player.state["bones"]) == n + 1
        assert before == (doc.signature(), store.time, store.state.play_range)
        if save:
            dialog_control(shell, ft.FilledButton, key="rig-apply").on_click(None)
            assert doc.session.document["bones"][-1]["parent"] == "head"
            assert doc.selected_bone() == doc.session.document["bones"][-1]["name"]
            store.undo()
            store.redo()
            store.undo()
        else:
            if shell.state.layout.compact:
                await wait_for(lambda: dialog_control(shell, ft.Image, key="rig-stage"))
            await capture(shell, "rig")
            dialog_control(shell, ft.TextButton, key="rig-cancel").on_click(None)
        await store.player.flush()
        assert len(store.player.state["bones"]) == n and doc.selected_bone() == "head"
        assert before == (doc.signature(), store.time, store.state.play_range)
    print("Added a child bone on a detached rig, cancelled, applied and verified rapid undo and redo", flush=True)


async def order_test(shell):
    from types import SimpleNamespace

    import flet as ft

    from app.ui.components.order_dialog import show_order

    store, doc = shell.editor, shell.editor.doc
    before = doc.signature(), store.time, doc.draw_order()
    for save in (False, True):
        show_order(shell)
        layers = await wait_for(lambda: dialog_control(shell, ft.ReorderableListView, key="order-list"))
        assert layers.controls[0].key == "order:" + before[2][-1]
        layers.on_reorder(SimpleNamespace(old_index=0, new_index=1))
        await wait_for(lambda: dialog_control(shell, ft.FilledButton, key="order-apply", disabled=False))
        await store.player.flush()
        assert (doc.signature(), store.time, doc.draw_order()) == before
        if save:
            dialog_control(shell, ft.FilledButton, key="order-apply").on_click(None)
            assert doc.draw_order()[-2:] == before[2][-2:][::-1]
            store.undo()
        else:
            await capture(shell, "draw-order")
            dialog_control(shell, ft.TextButton, key="order-cancel").on_click(None)
        await store.player.flush()
        assert (doc.signature(), store.time, doc.draw_order()) == before
    print("Draw-order drag preview, cancel, key and undo preserved the current time", flush=True)


async def check(shell, folder: Path):
    import flet as ft
    from PIL import Image

    from app.core.animation_render import ExportOptions
    from app.ui.components.mixer import show_mixer
    from app.ui.components.slot_dialog import show_color
    from app.ui.stores.editor_spine import SLOT

    viewer, editor = shell.viewer, shell.editor
    await shell.open_model(SPINEBOY)
    await ready(viewer)
    await palette(shell)
    actions = {action.key: action.index for action in viewer.state.actions}
    walk, run = actions["walk"], actions["run"]
    viewer.toggle_in_list(walk)
    viewer.toggle_in_list(run)
    viewer.set_play_mode("sequence")
    viewer.play_action(walk)
    await wait_for(lambda: viewer.state.action == run)
    viewer.set_play_mode("repeat")
    event = next(e for e in viewer.log.rows if e.motion == "walk" and e.name == "footstep" and e.time > 0)
    shell.viewing.on_key("E")
    await wait_for(lambda: dialog_control(shell, ft.Text, value="footstep"))
    shell.dismiss_dialog()
    viewer.visit_event(event)
    await viewer.player.flush()
    assert viewer.state.paused and abs(viewer.playhead - event.time) < .001
    viewer.play_action(walk)
    viewer.set_speed(0.5)
    viewer.toggle_mirror()
    await viewer.player.flush()
    viewer.locate(.1)
    shell.viewing.on_key("I")
    viewer.locate(.4)
    shell.viewing.on_key("O")
    viewer.locate(.375)
    viewer.toggle_play()
    await asyncio.sleep(.22)
    assert .1 <= viewer.playhead < .4
    viewer.set_play_mode("once")
    await wait_for(lambda: viewer.state.paused)
    assert abs(viewer.playhead - .4) < .0001, viewer.playhead
    print("Playlist, loop marks and stop on the selected end pose", flush=True)

    await exact_range(shell, editor=False)
    await comparison(shell, editor=False)
    await batch(shell, folder / "viewer_batch", editor=False)
    await clicks(shell)
    viewer.locate(.225)
    await viewer.player.flush()
    show_mixer(shell, editor=False)
    (await wait_for(lambda: dialog_control(shell, ft.TextButton, content="添加轨道"))).on_click(None)
    assert viewer.state.mixer
    dropdown = await wait_for(lambda: dialog_control(shell, ft.Dropdown, label="轨道 1"))
    from types import SimpleNamespace
    dropdown.on_select(SimpleNamespace(control=SimpleNamespace(value="run")))
    await wait_for(lambda: dialog_control(shell, ft.Dropdown, value="run"))
    weight = dialog_control(shell, ft.Slider, divisions=100)
    weight.on_change(SimpleNamespace(control=SimpleNamespace(value=.45)))
    await wait_for(lambda: dialog_control(shell, ft.Slider, value=.45))
    await capture(shell, "mixer")
    dialog_control(shell, ft.FilledButton, content="应用").on_click(None)
    await viewer.player.flush()
    assert viewer.player.state["overlays"] == {"1": "run"}
    await shell.viewing.edit()
    await ready(editor)
    await palette(shell, editing=True)
    doc = editor.doc
    assert editor.state.animation == "walk"
    assert doc.state.mixer[0].name == "run" and doc.state.mixer[0].alpha == .45
    await editor.player.flush()
    assert editor.player.state["overlays"] == {"1": "run"}
    show_mixer(shell, editor=True)
    (await wait_for(lambda: dialog_control(shell, ft.TextButton, content="清空"))).on_click(None)
    await editor.player.flush()
    assert not editor.player.state["overlays"]
    await wait_for(lambda: dialog_control(shell, ft.TextButton, content="清空", disabled=True))
    dialog_control(shell, ft.TextButton, content="取消").on_click(None)
    await editor.player.flush()
    assert editor.player.state["overlays"] == {"1": "run"}
    print("Clocked overlays applied in preview and restored after cancelling mixer edits", flush=True)
    before = doc.signature(), doc.bake_context(), editor.time, editor.state.play_range
    show_mixer(shell, editor=True)
    (await wait_for(lambda: dialog_control(shell, ft.TextButton, key="mixer-bake"))).on_click(None)
    button = await wait_for(lambda: dialog_control(shell, ft.TextButton, key="bake-run"))
    assert not button.disabled
    await button.on_click(None)
    await wait_for(lambda: dialog_control(shell, ft.Dropdown, key="bake-track"))
    assert before == (doc.signature(), doc.bake_context(), editor.time, editor.state.play_range)
    await capture(shell, "bake-tracks")
    dialog_control(shell, ft.FilledButton, key="bake-apply").on_click(None)
    await editor.player.flush()
    assert editor.state.animation == "Baked_1" and not doc.state.mixer
    assert not editor.player.state["overlays"]
    for reverse in (True, False, True):
        (editor.undo if reverse else editor.redo)()
        await editor.player.flush()
        if reverse:
            assert before == (doc.signature(), doc.bake_context(), editor.time, editor.state.play_range)
            assert editor.state.animation == "walk" and editor.player.state["overlays"] == {"1": "run"}
        else:
            assert editor.state.animation == "Baked_1" and not doc.state.mixer
    print("Sampled Spine mix, created an editable motion, restored the mixer on undo, verified redo", flush=True)
    await motion_tools(shell)
    await exact_range(shell, editor=True)
    assert abs(editor.time - .225) < 1e-5 and editor.state.speed == .5
    assert editor.state.play_range == (.1, .4) and not editor.state.looping and doc.state.mirrored
    await constraints(shell)
    await rig_test(shell)
    await mesh_tool(shell)
    await placement(shell)
    await pack_test(shell, folder)
    await record_drag(shell)
    doc.select(SLOT, "goggles")
    await editor.player.flush()
    assert editor.player.state.get("outline_bounds")
    await focus(shell)
    await order_test(shell)
    baseline = (await editor.player.capture()).tobytes()
    show_color(shell, "goggles")
    field = await wait_for(lambda: dialog_control(shell, ft.TextField, label="RRGGBBAA"))
    field.on_change(SimpleNamespace(control=SimpleNamespace(value="ffffff00")))
    await wait_for(lambda: dialog_control(shell, ft.TextField, value="ffffff00"))
    dialog_control(shell, ft.TextButton, content="试用").on_click(None)
    await editor.player.flush()
    assert not editor.state.dirty
    assert (await editor.player.capture()).tobytes() != baseline
    await capture(shell, "slot")
    dialog_control(shell, ft.TextButton, content="取消").on_click(None)
    await editor.player.flush()
    after = (await editor.player.capture()).tobytes()
    assert after == baseline and not editor.state.dirty
    print("Temporary slot alpha preview and pixel-identical cancel", flush=True)
    doc.toggle_hidden()
    doc.toggle_bones()
    await editor.player.flush()
    assert "goggles" in editor.player.state["hidden_slots"] and editor.player.state["bones_visible"]
    options = ExportOptions("pose", 300, 360, start=editor.time)
    pose = await editor.export_animation(folder / "pose.png", options, keep_view=True)
    with Image.open(pose) as frame:
        assert frame.size == (300, 360) and frame.getbbox()
    doc.toggle_bones()
    doc.select_track(*doc.tracks("walk")[0])
    await editor.player.flush()
    check_pose = await editor.export_animation(folder / "no_guides.png", options, keep_view=True)
    assert pose.read_bytes() == check_pose.read_bytes()
    print("Mirrored PNG with hidden goggles is identical with or without guides", flush=True)
    editor.add_key()
    assert editor.state.dirty
    await batch(shell, folder / "editor_batch", editor=True)
    await shell.viewing.look()
    await ready(viewer)
    assert viewer.player.paused and viewer.state.mirrored
    assert viewer.state.playlist == (walk, run)
    assert "goggles" in viewer.player.state["hidden_slots"]
    assert abs(viewer.playhead - .225) < 1e-5
    assert viewer.state.play_range == (.1, .4) and viewer.state.play_mode == "once"
    await shell.viewing.edit()
    await ready(editor)
    editor.select_animation("")
    await shell.viewing.look()
    await ready(viewer)
    assert viewer.player.state["animation"] is None, viewer.player.state["animation"]
    viewer.play_action(walk)
    await viewer.player.flush()
    assert viewer.player.state["animation"] == "walk"
    print("Edited preview, hidden slots, setup pose, and return to motion", flush=True)
    await image_sequence(shell)
    await create_test(shell, folder)


async def create_test(shell, folder):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    import flet as ft
    import flet_anim as anim
    from pages import walk
    from PIL import Image, ImageDraw

    from app.ui import routes
    from app.ui.services import pickers

    if not anim.available("spine", family="4.2"):
        return
    views = []
    base = folder / "create"
    base.mkdir()
    for name, box, color in (("1 body", (100, 100, 230, 190), (235, 167, 112, 255)),
                             ("2 wing", (76, 82, 163, 140), (67, 167, 159, 255)),
                             ("3 eye", (180, 120, 201, 141), (35, 47, 66, 255))):
        art = Image.new("RGBA", (304, 234))
        ImageDraw.Draw(art).ellipse(box, fill=color)
        image = base / (name + ".png")
        art.save(image)
        views.append(str(image))
    store = shell.editor
    shell.select(routes.EDITOR)
    await store.close_model()
    (await wait_for(lambda: next((c for c in walk(shell.page.views[0]) if c.key == "new-spine"), None))).on_click(None)
    button = await wait_for(lambda: dialog_control(shell, ft.FilledButton, key="create-art"))
    with patch.object(pickers, "pick_files", AsyncMock(return_value=views)):
        await button.on_click(None)
    await wait_for(lambda: dialog_control(shell, ft.Image, key="create-image"))
    canvas = dialog_control(shell, ft.GestureDetector, key="create-canvas")
    canvas.on_tap_down(SimpleNamespace(local_position=ft.Offset(canvas.width / 2, canvas.height / 2)))
    await wait_for(lambda: dialog_control(shell, ft.TextField, label="枢轴 X", value="152"))
    await capture(shell, "create")
    with patch.object(pickers, "pick_target", AsyncMock(return_value=str(base))):
        await dialog_control(shell, ft.FilledButton, key="create-save").on_click(None)
    await ready(store)
    assert store.doc.session.bone("1 body")["x"] == 0
    assert (base / "Model" / "Model.atlas").is_file() and store.doc.duration("idle") == 2
    print("Created a layered Spine project from artwork, set its pivot on the canvas and opened it", flush=True)
    await weight_test(shell)


async def weight_test(shell):
    from types import SimpleNamespace

    import flet as ft

    from app.ui.components.mesh_dialog import show_grid, show_weights

    store, doc = shell.editor, shell.editor.doc
    doc.select("slot", "1 body")
    before = doc.signature()
    for apply in (False, True):
        show_grid(shell)
        await wait_for(lambda: store.player.state.get("mesh", {}).get("token") == -1)
        assert doc.signature() == before
        if apply:
            dialog_control(shell, ft.FilledButton, key="grid-apply").on_click(None)
        else:
            await capture(shell, "grid")
            dialog_control(shell, ft.TextButton, key="grid-cancel").on_click(None)
        await store.player.flush()
    await wait_for(lambda: len(doc.mesh.points()) == 25)
    assert not doc.mesh.surface.weighted
    base = doc.signature()
    for apply in (False, True):
        show_weights(shell)
        await wait_for(lambda: dialog_control(shell, ft.Image, key="weight-heat"))
        menu = dialog_control(shell, ft.Dropdown, key="weight-bone-1")
        menu.on_select(SimpleNamespace(control=SimpleNamespace(value="2")))
        await wait_for(lambda: dialog_control(shell, ft.Dropdown, key="weight-bone-2"))
        canvas = dialog_control(shell, ft.GestureDetector, key="weight-map")
        canvas.on_pan_start(SimpleNamespace(local_position=ft.Offset(canvas.width / 2, 0)))
        canvas.on_pan_update(SimpleNamespace(local_position=ft.Offset(canvas.width / 2, canvas.height)))
        canvas.on_pan_end(None)
        (await wait_for(lambda: dialog_control(shell, ft.TextButton, key="weight-try", disabled=False))).on_click(None)
        await store.player.flush()
        assert doc.signature() == base
        if apply:
            dialog_control(shell, ft.FilledButton, key="weight-apply").on_click(None)
        else:
            await capture(shell, "weights")
            dialog_control(shell, ft.TextButton, key="weight-cancel").on_click(None)
        await store.player.flush()
    assert doc.mesh.surface.weighted and doc.signature() != base
    store.undo()
    assert doc.signature() == base
    store.redo()
    assert doc.mesh.surface.weighted
    store.undo()
    store.undo()
    doc.mesh.close()
    await store.player.flush()
    assert doc.signature() == before and doc.art.current()
    print("Converted one image to a grid, painted UV weights, previewed and restored the original artwork", flush=True)


async def image_sequence(shell):
    from types import SimpleNamespace

    import flet as ft
    import flet_anim as anim
    from pages import walk

    from app.ui import routes
    from app.ui.stores.editor_spine import SLOT

    target = ROOT / ".models/spine/4.2/spineboy/spineboy-pro.json"
    if not target.is_file() or not anim.available("spine", family="4.2"):
        return
    store = shell.editor
    shell.select(routes.EDITOR)
    await store.open(target)
    await ready(store)
    store.select_animation("walk")
    doc = store.doc
    doc.select(SLOT, "muzzle")
    doc.set_attachment("muzzle01")
    await store.player.flush()
    (await wait_for(lambda: next((c for c in walk(shell.page.views[0]) if c.key == "sequence-open"), None))).on_click(None)
    picker = await wait_for(lambda: dialog_control(shell, ft.Dropdown, label="播放方式"))
    picker.on_select(SimpleNamespace(control=SimpleNamespace(value="loop")))
    await wait_for(lambda: dialog_control(shell, ft.Dropdown, value="loop"))
    dialog_control(shell, ft.TextButton, content="试用").on_click(None)
    await store.player.flush()
    assert not doc.sequence("muzzle").existing
    await capture(shell, "sequence")
    dialog_control(shell, ft.FilledButton, content="写入帧").on_click(None)
    await store.player.flush()
    assert doc.sequence("muzzle").existing
    store.seek(.215)
    await store.player.flush()
    assert doc.region_of("muzzle")["name"] == "muzzle03"
    store.undo()
    assert not doc.sequence("muzzle").existing
    print("Converted consecutive regions to a Spine sequence, located the active texture, undid conversion", flush=True)


async def pack_test(shell, folder):
    from unittest.mock import AsyncMock, patch

    import flet as ft
    from PIL import Image

    from app.ui.components.atlas_dialog import show_pack
    from app.ui.services import pickers

    store, doc = shell.editor, shell.editor.doc
    signature = doc.signature(), store.time, store.view
    show_pack(shell)
    await wait_for(lambda: dialog_control(shell, ft.Image, key="pack-image"))
    await capture(shell, "atlas")
    extra = folder / "new-band.png"
    Image.new("RGBA", (30, 6), (219, 166, 180, 197)).save(extra)
    with patch.object(pickers, "pick_files", AsyncMock(return_value=[str(extra)])):
        await dialog_control(shell, ft.TextButton, key="pack-add").on_click(None)
    dest = folder / "repacked"
    dest.mkdir()
    await wait_for(lambda: (btn := dialog_control(shell, ft.FilledButton, key="pack-save")) and not btn.disabled)
    with patch.object(pickers, "pick_target", AsyncMock(return_value=str(dest))):
        await dialog_control(shell, ft.FilledButton, key="pack-save").on_click(None)
    target = next(dest.rglob("artwork.atlas"))
    assert "new-band" in target.read_text()
    assert signature == (doc.signature(), store.time, store.view)
    print("Atlas preview, additional artwork and new project did not disturb the source", flush=True)


async def placement(shell):
    import flet as ft
    from pages import walk

    from app.ui.stores.editor_spine import SLOT

    def button(key):
        return next((c for c in walk(shell.page.views[0]) if c.key == key), None)

    store = shell.editor
    doc, player = store.doc, store.player
    tool = doc.art
    doc.select(SLOT, "front-fist")
    (await wait_for(lambda: button("placement-open"))).on_click(None)
    await player.flush()
    assert not player.state["overlays"]
    initial = tool.current()
    matrix, stage = tool.matrix(), store.stage
    cx, cy = matrix.world((initial.fields["x"], initial.fields["y"]))
    sx, sy, tx, ty = player.state["projection"]
    w, h = stage.shown
    x, y = (stage.width + (cx * sx + tx) * w) / 2, (stage.height - (cy * sy + ty) * h) / 2
    before = (await player.capture()).tobytes()
    store.drag_start(x, y)
    assert tool.drag
    store.drag_move(x + 9, y + 3, 9, 3)
    assert not store.state.dirty
    assert (await player.flush()).image().tobytes() != before
    store.drag_cancel()
    assert (await player.flush()).image().tobytes() == before
    (await wait_for(lambda: button("variant-open"))).on_click(None)
    create = await wait_for(lambda: dialog_control(shell, ft.FilledButton, key="variant-create"))
    create.on_click(None)
    await player.flush()
    copy = tool.current()
    assert copy.ref != initial.ref and copy.fields == initial.fields
    assert doc.session.attachment_at("front-fist", "walk", store.time - .01) == initial.ref.name
    store.drag_start(x, y)
    store.drag_move(x + 10, y + 8, 10, 8)
    store.drag_end()
    await player.flush()
    moved = tool.current()
    final = matrix.world((moved.fields["x"], moved.fields["y"]))
    assert abs((final[0] - cx) * sx * w / 2 - 10) < .01
    assert abs((cy - final[1]) * sy * h / 2 - 8) < .01
    await capture(shell, "placement")
    store.undo()
    assert tool.current() == copy
    store.undo()
    assert tool.current() == initial and not store.state.dirty
    assert (await player.flush()).image().tobytes() == before
    tool.close()
    await player.flush()
    assert player.state["overlays"] == {"1": "run"}
    print("Slot image, mirrored placement, cancellation and keyed variant with undo preserved the other motions", flush=True)


async def mesh_tool(shell):
    from pages import walk

    from app.ui.stores.editor_spine import SLOT

    store, page = shell.editor, shell.page
    doc = store.doc
    doc.select(SLOT, "head")
    (await wait_for(lambda: next((c for c in walk(page.views[0]) if c.key == "mesh-open"), None))).on_click(None)
    await wait_for(lambda: next((c for c in walk(page.views[0]) if c.key == "mesh-key"), None))
    tool = doc.mesh
    await store.player.flush()
    assert not store.player.state["overlays"]
    points = tool.points()
    assert len(points) > 8, store.player.state.get("mesh")
    n = max(range(len(points)), key=lambda i: points[i][0])
    x, y = points[n]
    count = len(tool.keys)
    store.tapped(x, y)
    assert doc.state.vertices == (n,)
    store.drag_start(x, y)
    store.drag_move(x + 4, y + 2, 4, 2)
    await store.player.flush()
    assert not store.state.dirty
    store.drag_cancel()
    await store.player.flush()
    assert tool.points() == points
    store.drag_start(x, y)
    store.drag_move(x + 6, y + 2, 6, 2)
    store.drag_move(x + 9, y + 4, 3, 2)
    store.drag_end()
    await store.player.flush()
    moved = tool.points()[n]
    assert abs(moved[0] - x - 9) < .02 and abs(moved[1] - y - 4) < .02, (moved, x, y)
    assert store.state.dirty and len(tool.keys) == count + 1
    tool.select(tool.surface.adjacent(doc.state.vertices))
    await store.player.flush()
    await capture(shell, "mesh")
    store.undo()
    await store.player.flush()
    assert not store.state.dirty and tool.points() == points
    tool.close()
    await store.player.flush()
    assert store.player.state["overlays"] == {"1": "run"}
    print("Mirrored mesh drag, cancel and one-step undo restored every indexed vertex and overlay", flush=True)


async def constraints(shell):
    from types import SimpleNamespace

    import flet as ft
    from pages import walk

    store, page = shell.editor, shell.page
    doc = store.doc
    item = await wait_for(lambda: next((c for c in walk(page.views[0]) if c.key == "constraints"), None))
    item.on_click(None)
    field = await wait_for(lambda: next((c for c in walk(page.views[0]) if isinstance(c, ft.TextField) and c.tooltip == "mix"), None))
    field.on_submit(SimpleNamespace(control=SimpleNamespace(value=".76")))
    await store.player.flush()
    assert store.frames()[0]["mix"] == .76
    assert doc.state.constraint.name == "aim-ik"
    assert store.state.dirty
    await capture(shell, "constraints")
    store.undo()
    await store.player.flush()
    assert not store.frames() and not store.state.dirty
    doc.select_constraint(None)
    print("Keyed an IK constraint on the marked timeline and undid it", flush=True)


if __name__ == "__main__":
    exercise(__doc__, SPINEBOY, "spine", check)
