"""The editor on the official samples: its stores are real, only the player is a stand-in."""
import asyncio
import gc
import json
import os
import shutil
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from isolation import isolate

isolate()

import flet as ft
import flet_anim as anim
from pages import SIZES, PageCase, place, walk
from PIL import Image
from render_checks import assert_render

from app.core import motion_edit, motion_files
from app.core.animation_render import ExportOptions, SourceFileError
from app.core.spine_mix import Overlay
from app.i18n import tr
from app.live2d import EditorLive2D
from app.presentation.playback import LivePlayback, SpinePlayback
from app.presentation.viewport import Viewport
from app.spine import EditorSpine
from app.studio.psd_tasks import COMPONENTS
from app.ui import routes
from app.ui.components.curve_editor import CurveEditor, Track
from app.ui.layout import LayoutState
from app.ui.stores.appearance import DONE, PAINT, WRITE_BACK, PsdExport
from app.ui.stores.editor import READY
from app.ui.stores.editor_live2d import Dynamics
from app.ui.stores.editor_spine import BONE, REGION, SETUP, SLOT, TRANSLATE
from app.ui.stores.tasks import PARTS, TASKS, TEXTURES

MODELS = Path(__file__).resolve().parents[2] / ".models"
SPINEBOY = MODELS / "spine/3.8/spineboy/spineboy-pro.json"
HIYORI = MODELS / "live2d/Hiyori/Hiyori.model3.json"


class Player(ft.Image):
    """Remembers what it was asked to show."""

    def __init__(self, width=400, height=560):
        super().__init__("x.png")
        self.width, self.height, self.sent, self.state, self._view_transform = width, height, {}, {}, None

    def __getattr__(self, name):
        if name.startswith(("set_", "replace_", "load_", "hide_", "outline_", "mark_", "draw_", "pose_", "_send")) or name in ("play", "pause", "seek", "reload", "settle_expression"):
            return lambda *args, **kwargs: self.sent.__setitem__(name, args)
        raise AttributeError(name)


def pointer(x, y):
    return SimpleNamespace(local_position=ft.Offset(x, y))


class CurveEditorTest(unittest.TestCase):
    def test_timeline_zoom_keeps_pointer_and_snaps_only_keys(self):
        page = SimpleNamespace(theme_mode=ft.ThemeMode.LIGHT, platform_brightness=ft.Brightness.LIGHT)
        editor = CurveEditor(page, on_seek=lambda _: None, on_select=lambda _: None, on_change=lambda *_: None)
        editor._resized(SimpleNamespace(width=428, height=222))
        editor.show(Track("a", "a"), [], 2, play_range=(.4, .8), fps=25, snap=True, numbers=True, context=1)
        editor.zoom_time(2, .5)
        self.assertEqual(editor.visible_time, (.25, 1.25))
        self.assertEqual(editor._x(.5), 114)
        self.assertAlmostEqual(editor._time_at(editor._x(.537)), .52)
        self.assertAlmostEqual(editor._time_at(editor._x(.537), snap=False), .537)
        editor.zoom_time(0)
        self.assertAlmostEqual(editor.visible_time[0], .4)
        self.assertAlmostEqual(editor.visible_time[1], .8)
        editor.set_time(1.8)
        self.assertAlmostEqual(editor.visible_time[1], 2)
        editor.show(Track("a", "a"), [], 2, context=2)
        self.assertEqual(editor.visible_time, (0, 2))

    def test_drag_and_add(self):
        seen = []
        page = SimpleNamespace(theme_mode=ft.ThemeMode.LIGHT, platform_brightness=ft.Brightness.LIGHT)
        editor = CurveEditor(page, on_seek=lambda t: seen.append(("seek", round(t, 2))), on_select=lambda i: seen.append(("select", i)),
                             on_change=lambda f, i: seen.append(("change", [(round(k["time"], 2), round(k["value"], 1)) for k in f], i)))
        frames = [{"time": 0.0, "value": 0.0}, {"time": 1.0, "value": 5.0}, {"time": 2.0, "value": 0.0}]
        editor.show(Track("a", "a", limits=(0, 10)), frames, 2.0)
        editor._resized(SimpleNamespace(width=428, height=222))  # 200 px per second and per 12 units
        key = editor._x(1.0), editor._y(5.0)
        editor._down(pointer(*key))
        editor._move(pointer(key[0] + 100, editor._y(20)))
        editor._up(None)
        self.assertEqual(seen, [("select", 1), ("change", [(0.0, 0.0), (1.5, 10.0), (2.0, 0.0)], 1)])
        seen.clear()
        editor._down(pointer(editor._x(0.5), 5))
        editor._up(None)
        editor._add(pointer(editor._x(1.0), editor._y(8)))
        self.assertEqual(seen[0], ("seek", 0.5))
        self.assertEqual(seen[-1][1][1], (1.0, 8.0))


class EditorCopyTest(unittest.TestCase):
    def test_clone_keeps_artmeshes_and_pose_without_guides(self):
        actor = EditorLive2D("hero.model3.json")
        actor.set_drawables({"Hair": 0.0})
        actor.set_outlines(["Hair"])
        actor.set_pose({"Angle": 12.0})
        self.assertEqual(actor.clone()._changes(), [("drawables", {"Hair": 0.0}), ("pose", {"Angle": 12.0})])
        actor.set_drawables({})
        self.assertEqual(actor.clone()._changes(), [("pose", {"Angle": 12.0})])


class CameraChecks:
    async def test_catalog_panel_and_jump_accuracy(self):
        from app.ui.components.command_palette import show
        from app.ui.stage_commands import Catalog

        store = self.store
        store.create_animation("Test-pose", 1.5)
        catalog = Catalog(self.shell)
        self.assertEqual(catalog.results("> APNG", ())[0].key, "export_animation")
        self.assertEqual(catalog.results("@ Test-pose", ())[0].title, "Test-pose")
        before = self.doc.signature()
        catalog.results("1.25s", ())[0].action()
        self.assertAlmostEqual(store.time, 1.25)
        if hasattr(self.doc, "posing"):
            catalog.results("@ParamAngleX", ())[0].action()
            self.assertEqual(self.doc.state.parameter, "ParamAngleX")
        else:
            catalog.results("@bone head", ())[0].action()
            self.assertEqual(self.doc.state.name, "head")
        self.assertEqual(self.doc.signature(), before)
        show(self.shell)
        self.assertTrue(self.shell.key_catcher)
        await asyncio.sleep(.05)
        self.shell.key_catcher("Arrow Down")
        self.shell.key_catcher("Escape")
        self.assertIsNone(self.shell.key_catcher)

    async def test_pose_library_preview_and_keys(self):
        from app.core.pose_library import Book, Pose
        from app.ui.stores.pose_library import Trial

        store, doc = self.store, self.doc
        live = hasattr(doc, "posing")
        store.create_animation("transition", 1.2)
        store.locate(.2)
        trial = Trial(store)
        identifier = "ParamAngleX" if live else "head"
        values = (20.,) if live else (24., 2., 0., 1., 1., 0., 0.)
        target = Pose("target", ((identifier, values),))
        trial.update(trial.book.add(target))
        with tempfile.TemporaryDirectory() as folder:
            trial.file = Path(folder) / "poses.json"
            trial.save()
            self.assertEqual(Book.load(trial.file).poses[-1], target)
            trial.update(trial.book.without(len(trial.book.poses) - 1))
            Book(trial.kind).save(trial.file)
            with self.assertRaises(ValueError):
                trial.save()
        goal = trial.blend(target, .5, {identifier})
        plan = trial.plan(goal, 0., "linear")
        before = doc.signature()
        from app.core.animation_render import ScrubSession

        sample = await trial.preview(goal)
        default = await trial.preview(Pose("", ()))
        assert_render(self, default, sample, changed=True)
        scrub = ScrubSession()
        try:
            for requested, expected in ((goal, sample), (Pose("", ()), default), (goal, sample)):
                result = await trial.preview(requested, scrub=scrub)
                assert_render(self, result, expected)
        finally:
            await scrub.close()
        self.assertEqual(before, doc.signature())
        self.assertEqual(plan.conflicts, 0)
        self.assertTrue(trial.apply(plan, False))
        self.assertEqual(.2, store.time)
        after = Trial(store)
        self.assertEqual(dict(after.base.rows)[identifier][0], values[0] / 2)
        assert_render(self, sample, await after.preview(Pose("", ())))
        collision = after.plan(target, 0., "linear")
        self.assertGreater(collision.conflicts, 0)
        self.assertFalse(after.apply(collision, False))
        tween = after.plan(target, .4, "smooth")
        self.assertTrue(after.apply(tween, False))
        self.assertAlmostEqual(store.time, .6)
        store.locate(.4)
        self.assertAlmostEqual(dict(Trial(store).base.rows)[identifier][0], values[0] * .75, places=4)
        store.undo()
        store.undo()
        self.assertEqual(doc.signature(), before)

    async def test_record_gesture_and_restore(self):
        store, doc = self.store, self.doc
        live = hasattr(doc, "posing")
        if live:
            store.create_animation("gesture", 2.)
            x, y = 198, 105
        else:
            async with self.renderer.session() as renderer:
                store.player.state = (await renderer.frame(0, ("seek", .12))).state
                x, y = self.on_stage("head")
        store.seek(.12)
        store.set_range(.1, .45)
        before = doc.signature()
        self.shell.editing.on_key("R")
        self.assertEqual(store.state.recording, "armed")
        store.drag_start(x, y)
        self.assertEqual(store.state.recording, "capturing")
        store.drag_move(x + 5, y, 5, 0)
        self.shell.editing.on_key("Escape")
        self.assertIsNone(store.recorder.take)
        self.assertEqual(before, doc.signature())
        self.shell.editing.on_key("R")
        with patch("app.ui.components.recording_dialog.review") as review:
            store.drag_start(x, y)
            store.recorder._started -= .1
            store.drag_move(x + 4, y + 1, 4, 1)
            store.recorder._started -= .12
            store.drag_move(x - 2, y, -6, -1)
            store.recorder._started -= .14
            await asyncio.sleep(.09)
            store.drag_end()
            review.assert_called_once()
            _, take, lanes = review.call_args.args
        self.assertEqual(before, doc.signature())
        self.assertEqual(store.time, .12)
        self.assertEqual(take.raw[-1][0], .45)
        review_keys = [(lane.track, lane.keys(1, .002)) for lane in lanes]
        self.assertGreater(len(review_keys[0][1]), 2)
        take.inspect(review_keys, .27)
        take.restore()
        self.assertEqual(before, doc.signature())
        take.apply([(lane.track, lane.merge(lane.keys(1, .002), store.duration, take.fps, replace=True)) for lane in lanes])
        self.assertNotEqual(before, doc.signature())
        for lane in lanes:
            changed = doc.frames(take.name, lane.track)
            self.assertIn(.12, [f["time"] for f in changed])
            self.assertIn(.45, [f["time"] for f in changed])
        store.undo()
        self.assertEqual(before, doc.signature())
        self.assertEqual(store.state.play_range, (.1, .45))

    async def test_editor_camera_samples_preview_and_export(self):
        from app.studio.camera import Key
        from app.studio.camera import Track as Camera

        store, doc = self.store, self.doc
        store.create_animation("Camera", 1.)
        store._show(Viewport(.85, -.2, 0.))
        original = store.view
        shot = Camera((Key(.0, 1.), Key(.5, 1.8, .5, -.75), Key(1., .85)))
        self.assertTrue(store.camera.apply(shot))
        store.seek(.25)
        self.assertEqual(store.view, Viewport(*shot.at(.25)))
        self.assertEqual(store.player.sent["set_view"], shot.at(.25))
        self.assertEqual(store.curve._shots, (0., .5, 1.))
        self.assertEqual(store.camera.export_view("unset", enabled=True, still=False), ((.85, -.2, 0.), None))
        self.assertIn("Camera[0]" if store.state.kind == "live2d" else "Camera", store.camera.catalog())
        span = ExportOptions("png", 160, 196, fps=4, end=1.)
        with tempfile.TemporaryDirectory() as output:
            folder = await store.export_animation(Path(output) / "frames", span, keep_view=True)
            for index in range(4):
                seconds = index / span.fps
                store.seek(seconds)
                store.player._view_transform = store.player.sent["set_view"]
                pose = await doc.export_animation(None, replace(span, format="pose", start=seconds),
                                                  keep_view=True, progress=lambda _: None, cancelled=lambda: False)
                with Image.open(folder / f"frame_{index + 1:04d}.png") as file:
                    assert_render(self, pose, file)
        store.undo()
        self.assertFalse(store.camera.track().keys)
        self.assertEqual(store.view, original)
        store.redo()
        self.assertEqual(store.view, Viewport(*shot.at(store.time)))


@unittest.skipUnless(HIYORI.is_file() and anim.available("live2d"), "needs the sample model and the Live2D runtime")
class Live2DEditorTest(CameraChecks, PageCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.store = self.shell.editor
        self.shell.select(routes.EDITOR)
        self.store.stage_resized(400, 560)
        with patch("app.ui.stores.editor_live2d.EditorLive2D", lambda *a, **k: Player()):
            await self.store.open(HIYORI)
        self.assertEqual(self.store.state.error, "")
        self.store._ready(SimpleNamespace(control=self.store.player, data={"expressions": []}), self.store._generation)
        self.assertEqual(self.store.state.phase, READY)
        self.doc = self.store.doc

    async def asyncTearDown(self):
        self.store._ticker.cancel()
        await self.store.close_model()
        await super().asyncTearDown()

    async def test_invalid_parameter_input_reverts_and_the_next_value_is_applied(self):
        self.doc.select_parameter("ParamAngleX")
        self.doc.set_parameter("ParamAngleX", 2.5)
        await self.texts()

        def field():
            return next(c for c in walk(self.page.views[0]) if isinstance(c, ft.TextField) and c.width == 88)

        for value in ("inf", "xyz", "", "900"):
            current = field()
            current.on_focus(None)
            self.assertTrue(self.shell.typing)
            current.on_submit(SimpleNamespace(control=SimpleNamespace(value=value)))
            await self.texts()
            self.assertFalse(self.shell.typing)
            self.assertNotEqual(field().key, current.key)
            self.assertEqual(field().value, "2.5")
            self.assertEqual(self.doc.active_values(), {"ParamAngleX": 2.5})
        field().on_blur(SimpleNamespace(control=SimpleNamespace(value="3.25")))
        await self.texts()
        self.assertEqual(field().value, "3.25")
        self.assertEqual(self.doc.active_values(), {"ParamAngleX": 3.25})

    async def test_keys_and_history(self):
        store, doc = self.store, self.doc
        doc.select_parameter("ParamAngleX")
        before = len(store.frames())
        store.seek(1.5)
        doc.drag_parameter("ParamAngleX", 12.0)
        doc.drop_parameter()
        store.add_key()
        self.assertEqual(len(store.frames()), before + 1)
        self.assertEqual(store.frames()[store.state.key]["value"], 12.0)
        self.assertAlmostEqual(store.player.sent["set_pose"][0]["ParamAngleX"], 12.0, places=3)
        store.set_interpolation("stepped")
        store.change_key(values={"value": 500.0})
        self.assertEqual(store.frames()[store.state.key]["value"], 30.0)  # the parameter's limit
        store.delete_key()
        self.assertEqual(len(store.frames()), before)
        self.assertTrue(store.state.dirty)
        while store.state.can_undo:
            store.undo()
        self.assertFalse(store.state.dirty)

    async def test_what_the_preview_is_told(self):
        """Hidden ArtMeshes are not in the exported file: they count as a change and are handed to the player."""
        self.assertIsNone(self.store.edit_state())
        first = self.doc.drawables[0]["id"]
        self.store.edit(self.doc.session.set_drawable_visibility, [first], False)
        _signature, look = self.store.edit_state()
        player = Player()
        self.doc.dress(player, look)
        self.assertEqual(player.sent["set_drawables"], ({first: 0.0},))
        self.doc.undo()
        self.assertIsNone(self.store.edit_state())

    async def test_saved_hidden_drawables_are_applied_to_the_viewer_even_before_further_edits(self):
        store, doc = self.store, self.doc
        first = doc.drawables[0]["id"]
        store.edit(doc.session.set_drawable_visibility, [first], False)
        part = doc.parts[0]["id"]
        store.edit(doc.session.set_part_opacity, part, 0.45)
        with tempfile.TemporaryDirectory() as folder, patch("app.ui.stores.editor_live2d.EditorLive2D", lambda *a, **k: Player()):
            target = await store.save_copy(Path(folder))
            self.assertTrue(await store.open(target / "model.json"), store.state.error)
            self.assertFalse(store.state.dirty)
            _signature, appearance = store.edit_state()
            player = Player()
            store.doc.dress(player, appearance)
            self.assertEqual(player.sent["set_drawables"], ({first: 0.0},))
            self.assertEqual(player.sent["set_part_opacity"], (part, 0.45))

    async def test_animations(self):
        store = self.store
        count = len(self.doc.animations())
        store.create_animation("Wave", 1.0)
        self.assertEqual((store.state.animation, store.duration), ("Wave", 1.0))
        store.create_animation("Wave", 1.0)  # refused: the name is taken
        self.assertEqual(len(self.doc.animations()), count + 1)
        store.toggle_play()
        try:
            async with asyncio.timeout(3):
                while store.time <= 0.05:
                    await asyncio.sleep(.01)
        finally:
            store.pause()
        store.delete_animation()
        self.assertNotIn("Wave", self.doc.animations())

    async def test_direct_pose_preview_cancel_key_history_and_mirror(self):
        store, doc = self.store, self.doc
        doc.set_tool("pose")
        start = doc.pose(store.state.animation, store.time)
        dirty = doc.dirty

        def grab(x, y, dx=4.):
            store.drag_start(x, y)
            self.assertTrue(doc.posing.drag)
            drag = doc.posing.drag
            store.drag_move(x + dx, y, dx, 0.)
            self.assertEqual(doc.dirty, dirty)
            self.assertTrue(drag.values)
            self.assertEqual(store.player.sent["set_pose"][0], {**drag.pose, **drag.values})
            point = drag.anchor.position(doc.mesh({**drag.pose, **drag.values}))
            target = doc.canvas_point(x + dx, y)
            self.assertLess(abs(point[0] - target[0]) + abs(point[1] - target[1]), 2.)
            return drag.values

        values = grab(198, 105)
        self.assertGreater(len(values), 1)
        store.drag_cancel()
        self.assertEqual(store.player.sent["set_pose"][0], start)
        self.assertFalse(doc.active_values())
        doc.set_mirrored(True)
        mirrored = grab(202, 105, -4.)
        self.assertEqual(mirrored, values)
        store.drag_end()
        self.assertEqual(doc.active_values(), values)
        store.undo()
        self.assertFalse(doc.active_values())
        store.redo()
        self.assertEqual(doc.active_values(), values)
        store.undo()
        doc.set_mirrored(False)
        store.create_animation("Pose grab", 2.)
        store.seek(.72)
        doc.state.auto_key = True
        dirty = doc.dirty
        keys = grab(198, 105)
        store.drag_end()
        self.assertFalse(doc.active_values())
        self.assertEqual(set(doc.keyed("Pose grab")), set(keys))
        for identifier, value in keys.items():
            frame = doc.session.keyframes("Pose grab", identifier)[0]
            self.assertAlmostEqual(frame["time"], .72)
            self.assertAlmostEqual(frame["value"], value)
        store.undo()
        self.assertFalse(doc.keyed("Pose grab"))

    async def test_bake_live_output_undo_context_and_native_playback(self):
        from app.live2d import baking
        from app.studio.camera import Key
        from app.studio.camera import Track as Camera
        from app.ui.stores.editor_live2d import Dynamics

        store, doc = self.store, self.doc
        store.create_animation("Swing", 1.)
        doc.session.set_parameter_tracks("Swing", {
            "ParamAngleX": [{"time": 0., "value": -25.}, {"time": .5, "value": 25.}, {"time": 1., "value": -25.}],
            ("EyeBlink", "Model"): [{"time": 0., "value": .5}]})
        store.camera.apply(Camera((Key(.2, 1.1, 0., 0.),)))
        store.seek(.375)
        store.set_range(.1, .8)
        doc.set_parameter("ParamEyeLOpen", .28)
        doc.set_dynamics(Dynamics(physics=True, breath=True))
        before, context = doc.signature(), doc.bake_context()
        baked = await baking.sample(doc, "Swing", fps=24, manual=True)
        self.assertEqual(before, doc.signature())
        self.assertIn("EyeBlink", baked.flattened)
        self.assertIn("ParamEyeROpen", baked.values)
        self.assertIn("ParamEyeLOpen", baked.values)
        # The SDK breath effect also sways AngleX. Without effects, native
        # float precision alone must not cause an authored curve to be baked.
        self.assertIn("ParamAngleX", baked.values)
        doc.set_dynamics(Dynamics())
        fixed = await baking.sample(doc, "Swing", fps=24, manual=False)
        self.assertEqual(list(fixed.values), [])
        doc.restore_bake_context(context)
        self.assertEqual(len(baked.times), 25)
        tracks = baked.curves(doc.session, 0.)
        store.bake_motion("Baked", baked, tracks)
        self.assertEqual((store.time, store.state.play_range, store.state.animation), (.375, (.1, .8), "Baked"))
        self.assertEqual(doc.state.dynamics, Dynamics())
        self.assertFalse(doc.active_values())
        self.assertEqual(store.camera.catalog()["Baked[0]"], store.camera.catalog()["Swing[0]"])
        for i, t in enumerate(baked.times):
            actual = doc.pose("Baked", t)
            for key in baked.values:
                self.assertAlmostEqual(actual[key], baked.values[key][i], places=5)
        with tempfile.TemporaryDirectory() as folder:
            model = doc.export_model(Path(folder) / "copy")
            player = EditorLive2D(model, motion=None, physics=False, auto_blink=False, auto_breath=False, width=80, height=112)
            async with player.session() as renderer:
                await renderer.frame(0., ("motion", "Baked", 0, False))
                for i, t in enumerate(baked.times[:-1]):
                    frame = await renderer.frame(0., ("seek", t))
                    self.assertFalse([data for kind, data in frame.events if kind == "error"])
                    actual = await renderer.get_parameters()
                    for key in baked.values:
                        # The SDK seek clock uses float seconds and keeps accumulating
                        # over repeated seeks. Bound the error to 50 µs of local travel.
                        lane = baked.values[key]
                        slope = 24 * max(abs(lane[j] - lane[i]) for j in (max(0, i - 1), i + 1))
                        self.assertAlmostEqual(actual[key], lane[i], delta=2e-5 + slope * .00005, msg=(key, t))
        store.undo()
        self.assertEqual(before, doc.signature())
        self.assertEqual(context, doc.bake_context())
        self.assertEqual(store.state.animation, "Swing")
        store.redo()
        self.assertFalse(doc.state.dynamics.active or doc.active_values())
        self.assertEqual(store.state.animation, "Baked")

    async def test_selection(self):
        store, doc = self.store, self.doc
        self.store.set_task(PARTS)
        doc.set_tool("pick")
        store.tapped(200, 250)
        self.assertEqual(len(doc.state.selection), 1)
        doc.toggle_visible(doc.state.selection)
        self.assertEqual(store.player.sent["set_drawables"][0], {doc.state.selection[0]: 0.0})
        first = doc.state.selection[0]
        store.tapped(200, 250)
        self.assertNotIn(first, doc.state.selection)  # clicks go through what is hidden
        doc.set_tool("box")
        store.drag_start(150, 20)
        store.drag_move(250, 150, 0, 0)
        store.drag_end()
        self.assertGreater(len(doc.state.selection), 20)
        store.edit(doc.session.save_named_selection, "head", doc.state.selection)
        doc.undo_selection()
        doc.undo_selection()
        self.assertEqual(doc.state.selection, (first,))
        await self.texts()

    async def test_marked_loop_reports_events_across_both_edges(self):
        session = self.doc.session
        session.create_motion("Marks", 1.0)
        session.set_keyframes("Marks", "ParamAngleX", [{"time": 0, "value": 0}, {"time": 1, "value": 5}])
        for t, value in ((.05, "outside"), (.2, "in"), (.25, "start"), (.55, "last"), (.6, "out"), (.75, "skip")):
            motion_edit.edit_marker(session, "Marks", None, motion_edit.Marker(t, value))
        with tempfile.TemporaryDirectory() as tmp:
            model = self.doc.export_model(Path(tmp) / "marked")
            actor = EditorLive2D(model, width=100, height=112, physics=False)
            async with actor.session() as test:
                first = await test.frame(0, ("motion", "Marks", 0, True), ("play_window", [.2, .6], True), ("seek", .5))
                self.assertFalse([e for e in first.events if e[0] == "animation_event"])
                frame = await test.frame(.6)
                self.assertAlmostEqual(frame.state["time"], .3, places=5)
                self.assertEqual([v["name"] for k, v in frame.events if k == "animation_event"],
                                 ["last", "out", "in", "start", "last", "out", "in", "start"])
                self.assertEqual(frame.state["loops_crossed"], 2)
                after = await test.frame(.02)
                self.assertFalse([e for e in after.events if e[0] == "animation_event"])
                end = await test.frame(.4, ("play_window", [.2, .6], False))
                self.assertEqual([v["name"] for k, v in end.events if k == "animation_event"], ["last", "out"])
                self.assertTrue(end.state["completed"])

    async def test_mirroring_follows_the_view_and_point_selection(self):
        store, doc = self.store, self.doc
        view = Viewport(1.5, 0.1, -0.2)
        store._show(view)
        unflipped = doc.canvas_point(180, 270)
        doc.set_mirrored(True)
        self.assertEqual(store.player.sent["set_mirrored"], (True,))
        # The horizontal center of the panned 400 px stage is x=220.
        point = doc.canvas_point(260, 270)
        self.assertAlmostEqual(point[0], unflipped[0])
        self.assertAlmostEqual(point[1], unflipped[1])
        self.assertTrue(doc.preview_state().mirrored)
        self.assertFalse(doc.dirty)
        store.adopt(store.state.animation, view, live=replace(doc.preview_state(), mirrored=False))
        self.assertFalse(doc.state.mirrored)

    async def test_mirrored_pose_export_flips_pixels_and_protects_original_texture(self):
        store, doc = self.store, self.doc
        doc.set_parameter("ParamAngleX", 23)
        options = ExportOptions("pose", 111, 172)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = await store.export_animation(root / "before", options, keep_view=False)
            doc.set_mirrored(True)
            flipped = await store.export_animation(root / "after", options, keep_view=False)
            with Image.open(original) as a, Image.open(flipped) as b:
                self.assertNotEqual(a.tobytes(), b.tobytes())
                self.assertEqual(a.transpose(Image.Transpose.FLIP_LEFT_RIGHT).tobytes(), b.tobytes())
            source = root / "original.model3.json"
            source.write_text(json.dumps({"FileReferences": {"Textures": ["before.png"]}}))
            old = original.read_bytes()
            with patch.object(doc.session, "source_path", source):
                with self.assertRaises(SourceFileError):
                    await store.export_animation(original, options, keep_view=False)
            self.assertEqual(original.read_bytes(), old)
            self.assertFalse(store.state.busy)

    async def test_overview_shift_clipboard_and_typing(self):
        store, doc = self.store, self.doc
        store.create_animation("Notes", 2)
        for key in ("ParamAngleX", "ParamAngleY"):
            doc.select_parameter(key)
            store.set_frames([{"time": .1, "value": 2}, {"time": .2, "value": 6}])
        store.locate(.1)
        self.shell.typing = True
        self.shell.editing.on_key("Mod+X")
        self.shell.typing = False
        self.assertEqual(len(store.frames()), 2)
        self.shell.editing.on_key("Mod+X")
        self.assertEqual(len(store.frames()), 1)
        store.undo()
        self.assertEqual(len(store.frames()), 2)
        doc.select_parameter("ParamAngleX")
        store.locate(.3)
        self.shell.editing.on_key("Mod+V")
        self.assertEqual(store.frames()[-1]["value"], 2)
        self.shell.editing.on_key("Alt+Arrow Right")
        self.assertAlmostEqual(store.time, .3 + 1 / store.frame_rate)
        store.undo()
        store.undo()
        self.assertEqual(len(store.frames()), 2)
        store.locate(.1)
        tracks = doc.curve_tracks("Notes")
        self.assertTrue(store.keys.apply(tracks, (0, .3), "copy"))
        self.assertEqual(store.state.copied, 4)
        before = doc.signature()
        self.assertFalse(store.keys.paste())
        self.assertEqual(doc.signature(), before)
        store.seek(1)
        self.assertTrue(store.keys.paste())
        self.assertEqual([len(doc.frames("Notes", t)) for t in tracks], [4, 4])
        store.undo()
        self.assertEqual(doc.signature(), before)
        self.assertTrue(store.keys.apply(tracks, (0, .3), "shift", 3))
        self.assertAlmostEqual(store.frames()[0]["time"], .1 + 3 / store.frame_rate)
        store.undo()
        self.assertEqual(doc.signature(), before)
        self.shell.editing.on_key("D")
        await self.texts()
        sheet = self.page._dialogs.controls[-1]
        self.assertEqual(len([c for c in walk(sheet) if isinstance(c, ft.Checkbox)]), 2)
        self.page.pop_dialog()

    async def test_part_tracks_and_pose_switch(self):
        store, doc = self.store, self.doc
        store.create_animation("Fade", 2.)
        doc.select_part_track("PartEye")
        await self.texts()
        self.assertTrue(any(c.key == "parttrack:PartEye" for c in walk(self.page.views[0])))
        store.seek(.25)
        doc.key_part(.8)
        store.seek(.75)
        doc.key_part(.1)
        store.seek(.5)
        self.assertAlmostEqual(doc.part_opacities("Fade", .5)["PartEye"], .45)
        self.assertAlmostEqual(doc.readout.value, .45)
        store.add_key()
        self.assertEqual(len(store.frames()), 3)
        doc.select_part_track("PartArmB")
        doc.key_part(1., group=True)
        self.assertEqual(doc.part_opacities("Fade", .5)["PartArmA"], 0.)
        self.assertEqual(doc.part_opacities("Fade", .5)["PartArmB"], 1.)
        store.undo()
        self.assertEqual(doc.keyed_parts("Fade"), ("PartEye",))
        store.redo()
        self.assertEqual(len(doc.curve_tracks("Fade")), 3)
        with tempfile.TemporaryDirectory() as folder:
            model = doc.save_copy(Path(folder) / "saved", editor_timeline=doc.timeline_state())
            restored = type(doc.session)(model)
            try:
                self.assertEqual(restored.keyframes("Fade[0]", ("PartArmB", "PartOpacity"))[0]["time"], .5)
                self.assertEqual(len(restored.keyframes("Fade[0]", ("PartArmB", "PartOpacity"))), 1)
                self.assertEqual(restored.editor_timeline["part"], "PartArmB")
            finally:
                restored.close()
        doc.select_parameter("ParamAngleX")
        self.assertEqual(store.track.key, "ParamAngleX")
        self.assertFalse(doc.state.part_track)

    async def test_model_channels_and_linked_holds(self):
        store, doc = self.store, self.doc
        store.create_animation("Linked", 2.)
        doc.select_model_track("EyeBlink")
        await self.texts()
        self.assertEqual({c.key for c in walk(self.page.views[0]) if str(c.key).startswith("modeltrack:")},
                         {"modeltrack:Opacity", "modeltrack:EyeBlink", "modeltrack:LipSync"})
        store.seek(.5)
        doc.key_model(.5)
        doc.select_model_track("LipSync")
        doc.key_model(.3)
        doc.select_parameter("ParamEyeLOpen")
        doc.set_parameter("ParamEyeLOpen", .4)
        doc.set_parameter("ParamMouthOpenY", .43)
        doc.key_manual()
        self.assertAlmostEqual(store.frames()[0]["value"], .8)
        self.assertAlmostEqual(doc.session.keyframes("Linked", "ParamMouthOpenY")[0]["value"], .13)
        pose = doc.pose("Linked", .5)
        self.assertAlmostEqual(pose["ParamEyeLOpen"], .4)
        self.assertAlmostEqual(pose["ParamEyeROpen"], .5)
        self.assertAlmostEqual(pose["ParamMouthOpenY"], .43)
        doc.select_model_track()
        doc.key_model(.5)
        store.seek(1.5)
        doc.key_model(.1)
        store.seek(1.)
        self.assertAlmostEqual(doc.readout.value, .3)
        store._preview_key({"time": 1., "value": .7})
        self.assertEqual(store.player.sent["set_model_opacity"], (.7,))
        self.assertEqual(len(store.frames()), 2)
        store._preview_key(None)
        self.assertAlmostEqual(store.player.sent["set_model_opacity"][0], .3)
        store.add_key()
        self.assertEqual(len(store.frames()), 3)
        self.assertEqual(len(doc.curve_tracks("Linked")), 5)
        store.undo()
        self.assertEqual(len(store.frames()), 2)
        doc.select_model_track("EyeBlink")
        doc.key_model(0.)
        doc.select_parameter("ParamEyeLOpen")
        doc.set_parameter("ParamEyeLOpen", .4)
        doc.key_manual()
        self.assertEqual(doc.active_values(), {"ParamEyeLOpen": .4})
        self.assertEqual(len(store.frames()), 1)
        self.assertEqual(store.state.animation, "Linked")

    async def test_model_tracks_match_saved_sdk_pose_and_export(self):
        store, doc = self.store, self.doc
        store.create_animation("Together", 1.)
        for track, value in (("EyeBlink", .4), ("LipSync", .3), ("Opacity", .5)):
            doc.select_model_track(track)
            store.seek(.25)
            doc.key_model(value)
        for identifier, value in (("ParamEyeLOpen", .75), ("ParamMouthOpenY", .2)):
            doc.session.set_keyframes("Together", identifier, [{"value": value, "time": .25}])
        store.changed()
        pose = doc.pose("Together", .25)
        with tempfile.TemporaryDirectory() as folder:
            model = doc.save_copy(Path(folder) / "saved", editor_timeline=doc.timeline_state())
            restored = type(doc.session)(model)
            try:
                self.assertEqual(restored.editor_timeline["model"], "Opacity")
                for track in doc.keyed_models("Together"):
                    self.assertEqual(restored.keyframes("Together[0]", (track, "Model")), doc.session.keyframes("Together", (track, "Model")))
            finally:
                restored.close()
            actor = EditorLive2D(model, motion=("Together", 0), loop=False, auto_blink=False, auto_breath=False,
                                 physics=False, width=200, height=260, pixel_ratio=1)
            async with actor.session() as session:
                frame = await session.frame(0, ("seek", .25))
                self.assertFalse([e for e in frame.events if e[0] == "error"], frame.events)
                self.assertAlmostEqual(frame.state["model_opacity"], .5)
                parameters = await session.get_parameters()
                for key in ("ParamEyeLOpen", "ParamEyeROpen", "ParamMouthOpenY"):
                    self.assertAlmostEqual(parameters[key], pose[key], places=4)
                self.assertEqual(frame.image().getchannel("A").getextrema(), (0, 128))
            output = await store.export_animation(Path(folder) / "fade.png", ExportOptions("pose", 200, 260, start=.25), keep_view=False)
            with Image.open(output) as image:
                self.assertEqual(image.getchannel("A").getextrema(), (0, 128))
                self.assertEqual(image.tobytes(), frame.image().tobytes())

    async def test_standalone_part_keys_render_in_sdk_and_export(self):
        store, doc = self.store, self.doc
        store.create_animation("Blink", 1.)
        doc.select_part_track("PartEye")
        store.seek(.25)
        doc.key_part(.1)
        with tempfile.TemporaryDirectory() as folder:
            model = doc.export_model(Path(folder) / "model")
            actor = EditorLive2D(model, motion=("Blink", 0), loop=False, auto_blink=False, auto_breath=False, physics=False,
                                 width=300, height=420, pixel_ratio=1)
            async with actor.session() as session:
                from_curve = await session.frame(0, ("seek", .25))
                fixed = await session.frame(0, ("part", "PartEye", .1))
                normal = await session.frame(0, ("part", "PartEye", 1.))
                self.assertFalse([e for e in from_curve.events if e[0] == "error"], from_curve.events)
                self.assertNotEqual(fixed.image().tobytes(), normal.image().tobytes())
                self.assertEqual(from_curve.image().tobytes(), fixed.image().tobytes())
            png = await store.export_animation(Path(folder) / "blink.png", ExportOptions("pose", 300, 420, start=.25), keep_view=False)
            with Image.open(png) as image:
                self.assertIsNotNone(image.getbbox())
        self.assertIn("PartEye", doc._parts)

    async def test_expression_edits_undo_redo_and_native_export(self):
        from app.studio.expression_editing import Expression, Operand
        from app.ui.components.expression_dialog import show_expression

        doc, store = self.doc, self.store
        name = "ParamAngleX"
        effect = Expression((Operand(name, -23),))
        doc.set_parameter(name, 5)
        show_expression(self.shell)
        await self.texts()
        sheet = self.page._dialogs.controls[-1]
        self.assertTrue(any(c.key == "operand:ParamAngleX" for c in walk(sheet)))
        self.page.pop_dialog()
        doc.save_expression("Demo", effect)
        self.assertEqual(doc.state.dynamics.expression, "Demo")
        self.assertEqual(doc.state.expressions, ("Demo",))
        self.assertIn("Demo", store.player.sent["set_expression_library"][0])
        store.undo()
        self.assertEqual(doc.state.expressions, ())
        self.assertEqual(doc.state.dynamics.expression, "")
        store.redo()
        self.assertEqual(doc.state.expressions, ("Demo",))
        doc.set_dynamics(Dynamics(expression="Demo"))
        with tempfile.TemporaryDirectory() as folder:
            span = ExportOptions("gif", 200, 260, fps=5, start=0, end=.5)
            with_effect = await store.export_animation(Path(folder) / "test.gif", span, keep_view=False)
            doc.set_dynamics(Dynamics())
            without = await store.export_animation(Path(folder) / "off.gif", span, keep_view=False)
            self.assertNotEqual(with_effect.read_bytes(), without.read_bytes())

    async def test_motion_dialogs_and_markers(self):
        from app.ui.components.motion_dialog import show_import

        store, doc = self.store, self.doc
        store.create_animation("Notes", 2)
        store.set_marker(None, motion_edit.Marker(.4, "First"))
        store.set_marker(None, motion_edit.Marker(1.5, "Last"))
        self.assertEqual(store.curve._markers, (.4, 1.5))
        self.shell.editing.on_key("Alt+[")
        self.assertEqual(store.time, .4)
        self.shell.editing.on_key("Alt+]")
        self.assertEqual(store.time, 1.5)
        store.set_range(.25, 1.5)
        store.set_timing(motion_edit.Timing(4, 24, False), stretch=True)
        self.assertEqual(store.time, 3)
        self.assertEqual(store.state.play_range, (.5, 3))
        self.assertEqual(store.frame_rate, 24)
        self.assertFalse(store.state.looping)
        for shortcut in ("E", "Mod+T"):
            self.shell.editing.on_key(shortcut)
            await self.texts()
            dialog = self.page._dialogs.controls[-1]
            self.assertTrue(any(isinstance(c, ft.TextField) for c in walk(dialog)))
            self.page.pop_dialog()
            await self.texts()
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "Notes.motion3.json"
            with patch("app.ui.editing.pickers.pick_save", return_value=str(target)), patch.object(self.shell, "saved"):
                await self.shell.editing.export_motion()
            clips = motion_files.read(target)
            show_import(self.shell, clips)
            await self.texts()
            dialog = self.page._dialogs.controls[-1]
            self.assertIn("Notes_2", [c.value for c in walk(dialog) if isinstance(c, ft.TextField)])
            self.page.pop_dialog()
            store.import_motions(((clips[0], "Take"),))
        self.assertEqual(store.state.animation, "Take")
        self.assertEqual(store.curve._markers, (.8, 3))
        store.rename_animation("Reprise")
        self.assertIn("Reprise", doc.animations())
        store.undo()
        self.assertIn("Take", doc.animations())

    async def test_multiple_parameters_can_be_keyed_and_undone_together(self):
        store, doc = self.store, self.doc
        store.create_animation("Wave", 1.0)
        doc.select_parameter("ParamAngleX")
        store.seek(0.5)
        doc.set_parameter("ParamAngleX", 13)
        doc.set_parameter("ParamAngleY", -9)
        self.assertEqual(doc.state.manual_count, 2)
        self.shell.editing.on_key("Mod+K")
        self.assertEqual(doc.state.manual_count, 0)
        self.assertEqual(doc.session.keyframes("Wave", "ParamAngleX")[0]["value"], 13)
        self.assertEqual(doc.session.keyframes("Wave", "ParamAngleY")[0]["value"], -9)
        store.undo()
        self.assertEqual(doc.keyed("Wave"), ())
        self.assertEqual(doc.active_values(), {"ParamAngleX": 13, "ParamAngleY": -9})
        store.redo()
        self.assertEqual(doc.active_values(), {})
        self.assertEqual(doc.session.parameter_overrides, {})
        self.assertEqual(set(doc.keyed("Wave")), {"ParamAngleX", "ParamAngleY"})
        store.seek(0.6)
        doc.set_parameter("ParamAngleY", 10)
        self.assertEqual(doc.active_values(), {"ParamAngleY": 10})
        store.undo()
        self.assertNotIn("ParamAngleX", doc.active_values())

    async def test_undo_reinstates_preview_holds_only_at_their_original_cursor(self):
        store, doc = self.store, self.doc
        name = store.state.animation
        doc.select_parameter("ParamAngleX")
        live = LivePlayback(0.42, 1.0, True, "", False, False, False, (("ParamAngleX", 15.0), ("ParamAngleY", -3.0)))
        store.adopt(name, Viewport(), live=live)
        before = doc.signature()
        self.assertFalse(doc.dirty)
        store.add_key()
        self.assertEqual(doc.active_values(), {"ParamAngleY": -3.0})
        store.undo()
        self.assertEqual(doc.active_values(), dict(live.parameters))
        self.assertEqual(doc.signature(), before)
        self.assertFalse(doc.dirty)
        self.assertFalse(doc.timeline_state()["held"])
        store.redo()
        self.assertEqual(doc.active_values(), {"ParamAngleY": -3.0})
        store.undo()
        doc.set_parameter("ParamAngleZ", 8)
        doc.key_manual()
        self.assertFalse(doc.active_values())
        store.undo()
        self.assertEqual(doc.active_values(), {**dict(live.parameters), "ParamAngleZ": 8})
        self.assertEqual(doc.timeline_state()["held"], ["ParamAngleZ"])
        store.redo()
        store.seek(0.9)
        store.undo()
        self.assertFalse(doc.active_values())
        self.assertEqual(store.time, 0.9)

    async def test_single_key_and_release_leave_other_manual_tracks_alone(self):
        store, doc = self.store, self.doc
        store.create_animation("Wave", 1.0)
        doc.select_parameter("ParamAngleX")
        store.seek(0.25)
        doc.set_parameter("ParamAngleX", 10)
        doc.set_parameter("ParamAngleY", -13)
        doc.toggle_filter("only_manual")
        self.assertEqual({c.data for c in doc.parameters.controls}, {"ParamAngleX", "ParamAngleY"})
        store.add_key()
        self.assertEqual(doc.keyed("Wave"), ("ParamAngleX",))
        self.assertEqual(doc.active_values(), {"ParamAngleY": -13})
        self.assertEqual(doc.session.parameter_overrides, doc.active_values())
        self.assertEqual([c.data for c in doc.parameters.controls], ["ParamAngleY"])
        store.undo()
        self.assertEqual(doc.active_values(), {"ParamAngleX": 10, "ParamAngleY": -13})
        doc.release_parameter("ParamAngleX")
        self.assertEqual(doc.active_values(), {"ParamAngleY": -13})
        store.undo()
        self.assertEqual(doc.active_values(), {"ParamAngleX": 10, "ParamAngleY": -13})
        store.seek(0.5)
        self.assertFalse(doc.state.only_manual)
        self.assertEqual(doc.state.manual_count, 0)

    async def test_undo_never_reactivates_an_earlier_parameter_at_a_new_cursor(self):
        store, doc = self.store, self.doc
        store.create_animation("Turn", 1.0)
        doc.set_parameter("ParamAngleX", 14)
        store.seek(0.4)
        doc.drag_parameter("ParamAngleX", -2)
        doc.drag_parameter("ParamAngleX", -7)
        doc.drop_parameter()
        store.undo()
        self.assertFalse(doc.active_values())
        store.redo()
        self.assertEqual(doc.active_values(), {"ParamAngleX": -7})
        store.seek(0.6)
        doc.set_parameter("ParamAngleX", 3)
        store.undo()
        self.assertFalse(doc.active_values())
        store.seek(0.8)
        store.redo()
        self.assertFalse(doc.active_values())

    async def test_clearing_or_releasing_borrowed_values_is_undoable_without_dirtying_the_model(self):
        store, doc = self.store, self.doc
        live = LivePlayback(0.4, 1.0, True, "", False, False, False, (("ParamAngleX", 9.0), ("ParamAngleY", 10.0)))
        store.adopt(store.state.animation, Viewport(), live=live)
        doc.release_parameter("ParamAngleX")
        self.assertEqual(doc.active_values(), {"ParamAngleY": 10.0})
        store.undo()
        self.assertEqual(doc.active_values(), dict(live.parameters))
        doc.reset_parameters()
        self.assertFalse(doc.active_values())
        store.undo()
        self.assertEqual(doc.active_values(), dict(live.parameters))
        self.assertFalse(doc.dirty)
        self.assertFalse(doc.timeline_state()["held"])
        store.redo()
        self.assertFalse(doc.active_values())

    async def test_frame_and_key_navigation_uses_motion_rate_without_edits(self):
        store, doc = self.store, self.doc
        store.create_animation("Wave", 1.0)
        doc.select_parameter("ParamAngleX")
        for t, v in [(0.1, 8), (0.5, -9), (0.9, 19)]:
            store.seek(t)
            doc.set_parameter("ParamAngleX", v)
            store.add_key()
        before = doc.signature()
        store.locate(0.31)
        self.assertIsNone(store.state.key)
        self.shell.editing.on_key(".")
        self.assertAlmostEqual(store.time, 10 / 30)
        self.shell.editing.on_key(",")
        self.assertAlmostEqual(store.time, 9 / 30)
        self.shell.editing.on_key("]")
        self.assertEqual((store.state.key, store.time), (1, 0.5))
        self.assertEqual(doc.readout.value, -9)
        self.shell.editing.on_key("[")
        self.assertEqual((store.state.key, store.time), (0, 0.1))
        self.assertEqual(doc.readout.value, 8)
        with patch("app.ui.editing.prompt_time", return_value=0.9):
            await self.shell.editing.jump_time()
        self.assertEqual((store.state.key, store.time), (2, 0.9))
        self.assertEqual(doc.signature(), before)

    async def test_drag_previews_live_pose_and_cancellation_rolls_back(self):
        store, doc = self.store, self.doc
        store.create_animation("Wave", 1)
        doc.select_parameter("ParamAngleX")
        store.seek(0.25)
        doc.set_parameter("ParamAngleX", 12)
        store.add_key()
        editor = store.curve
        editor._resized(SimpleNamespace(width=428, height=222))
        before = doc.signature()

        def drag():
            editor._down(pointer(editor._x(0.25), editor._y(12)))
            editor._move(pointer(editor._x(0.5), editor._y(-10)))
            self.assertAlmostEqual(store.player.sent["set_pose"][0]["ParamAngleX"], -10)
            self.assertAlmostEqual(doc.readout.value, -10)
            self.assertEqual(doc.signature(), before)

        drag()
        editor._cancel(None)
        self.assertAlmostEqual(doc.readout.value, 12)
        self.assertEqual(store.time, 0.25)
        self.assertEqual(doc.signature(), before)
        drag()
        editor._up(None)
        self.assertAlmostEqual(store.time, 0.5)
        self.assertAlmostEqual(store.frames()[0]["value"], -10)
        store.undo()
        self.assertEqual(doc.signature(), before)

    async def test_borrowed_preview_values_do_not_change_the_project(self):
        store, doc = self.store, self.doc
        name = next(iter(doc.animations()))
        live = LivePlayback(0.25, 0.5, True, "Smile", True, False, True, (("ParamAngleX", 15.0), ("unknown", 1)))
        store.adopt(name, Viewport(1.5, 0.1, -0.2), live=live)
        self.assertEqual(store.time, 0.25)
        self.assertEqual(store.state.zoom, 150)
        self.assertEqual(doc.preview_state(), replace(live, parameters=live.parameters[:1]))
        self.assertEqual(store.player.sent["set_pose"][0]["ParamAngleX"], 15)
        self.assertFalse(doc.dirty)
        self.assertIsNone(store.edit_state())
        doc.drag_parameter("ParamAngleX", -6.0)
        doc.drop_parameter()
        self.assertEqual(doc.active_values(), {"ParamAngleX": -6.0})
        store.seek(0.5)
        self.assertEqual(doc.active_values(), {})
        self.assertEqual(doc.pose(name, 0.5), doc.session.pose_at(name, 0.5))

    async def test_viewer_round_trip_keeps_only_unchanged_editor_values_at_the_same_key(self):
        store, doc = self.store, self.doc
        store.create_animation("Return", 1.0)
        doc.select_parameter("ParamAngleX")
        store.set_frames([{"time": 0.5, "value": 2.0}], 0)
        doc.set_parameter("ParamAngleY", -9)
        doc.set_parameter("ParamAngleZ", 12)
        before = doc.signature()
        live = doc.preview_state()
        self.assertTrue(live.paused)
        store.adopt("Return", Viewport(), live=replace(live, seconds=0.500001))
        self.assertEqual(store.state.key, 0)
        self.assertEqual(set(doc.timeline_state()["held"]), {"ParamAngleY", "ParamAngleZ"})
        changed = replace(live, parameters=(("ParamAngleY", -9), ("ParamAngleZ", -12), ("ParamAngleX", 10)))
        store.adopt("Return", Viewport(), live=changed)
        self.assertEqual(doc.timeline_state()["held"], ["ParamAngleY"])
        self.assertEqual(doc.active_values(), dict(changed.parameters))
        self.assertEqual(doc.signature(), before)
        store.adopt("Return", Viewport(), live=replace(changed, seconds=0.6, paused=False))
        self.assertIsNone(store.state.key)
        self.assertFalse(doc.timeline_state()["held"])
        self.assertFalse(doc.preview_state().paused)
        store.locate(0.5)
        self.assertEqual(store.state.key, 0)
        self.assertTrue(doc.preview_state().paused)
        store.toggle_play()
        self.assertIsNone(store.state.key)
        self.assertFalse(doc.preview_state().paused)
        store.pause()
        self.assertTrue(doc.preview_state().paused)

    async def test_preview_motion_keys_match_saved_copy(self):
        store, doc = self.store, self.doc
        originals = doc.preview_keys(edited=False)
        store.select_animation(next(iter(originals.values())))
        store.delete_animation()
        store.create_animation("Wave", 1.0)
        store.seek(0.75)
        doc.select_parameter("ParamAngleX")
        doc.set_parameter("ParamAngleX", -22)
        store.add_key()
        saved = doc.preview_keys(edited=True)
        self.assertEqual(saved["Wave[0]"], "Wave")
        self.assertNotIn("Wave[0]", doc.preview_keys(edited=False))
        with tempfile.TemporaryDirectory() as folder:
            path = doc.export_model(Path(folder, "model"))
            self.assertEqual(list(saved), [a.key for a in anim.list_actions(path)])
        store.set_range(0.15, 0.9)
        store.delete_animation()
        self.assertEqual(store.time, 0)
        self.assertIsNone(store.state.play_range)
        self.assertIsNone(store.state.key)

    async def test_quick_pause_and_resume_stops_the_old_clock(self):
        store = self.store
        store.toggle_play()
        previous = store._play_task
        await asyncio.sleep(0)
        store.pause()
        store.toggle_play()
        await asyncio.sleep(0)
        self.assertTrue(previous.done())
        self.assertFalse(store._play_task.done())
        store.pause()

    async def test_pose_and_animation_share_the_visible_values(self):
        store, doc = self.store, self.doc
        store.create_animation("Wave", 1)
        doc.set_parameter("ParamAngleX", 28.0)
        first = tuple(doc.displayed_pose().items())
        options = ExportOptions("png", 150, 180, fps=2, end=1)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fixed = await store.export_animation(root / "fixed", options, keep_view=False)
            plain = await store.export_animation(root / "plain", replace(options, include_manual=False), keep_view=False)
            doc.set_parameter("ParamAngleX", -28.0)
            store.state.animation = ""  # a model without any motion can still export a pose
            still = await store.export_animation(root / "pose", replace(options, format="pose", pose_values=first), keep_view=True)
            self.assertEqual(still, root / "pose.png")
            with Image.open(still) as pic, Image.open(fixed / "frame_0001.png") as a, Image.open(plain / "frame_0001.png") as b:
                self.assertEqual(pic.mode, "RGBA")
                self.assertEqual(pic.size, (150, 180))
                self.assertEqual(pic.tobytes(), a.tobytes())
                self.assertNotEqual(pic.tobytes(), b.tobytes())
        self.assertFalse(store.state.busy)
        self.assertIsNone(store.state.progress)

    async def test_freeze_displayed_dynamics(self):
        self.doc.set_dynamics(Dynamics(physics=True))
        self.store.player.state = {"values": {"ParamAngleX": 13}}
        self.assertEqual(self.doc.displayed_pose()["ParamAngleX"], 13)
        self.doc.set_dynamics(Dynamics())
        self.assertEqual(self.doc.displayed_pose(), self.doc.pose(self.store.state.animation, self.store.time))

    async def test_effect_readout_follows_rendered_value_while_keying_the_base(self):
        store, doc = self.store, self.doc
        self.shell.state.panel_open = True
        store.create_animation("Face", 1.0)
        doc.select_parameter("ParamAngleX")
        doc.set_parameter("ParamAngleX", 5.0)
        doc.set_dynamics(Dynamics(expression="Smile"))
        store.player.state = {"values": {"ParamAngleX": -11.25}}
        shown = tr("Shown", "画面", "表示値")
        async with asyncio.timeout(3):
            while f"{shown} -11.25" not in await self.texts():
                pass
        field = next(c for c in walk(self.page.views[0]) if isinstance(c, ft.TextField) and c.width == 88)
        self.assertEqual(field.value, "5")
        field.on_focus(None)
        store.player.state = {"values": {"ParamAngleX": 7.125}}
        async with asyncio.timeout(3):
            while f"{shown} 7.12" not in await self.texts():
                pass
        self.assertTrue(self.shell.typing)
        self.assertEqual(doc.readout.value, 5.0)
        field.on_blur(SimpleNamespace(control=SimpleNamespace(value="5")))
        store.add_key()
        self.assertEqual(store.frames()[0]["value"], 5.0)
        doc.set_dynamics(Dynamics())
        self.assertNotIn(f"{shown} 7.12", await self.texts())

    async def test_live2d_export_with_physics(self):
        motion = next(m for m in self.doc.session.motion_catalog() if m["entry"]["File"].endswith("Hiyori_m06.motion3.json"))
        self.store.select_animation(motion["name"])
        self.doc.set_dynamics(Dynamics(physics=True))
        with tempfile.TemporaryDirectory() as folder:
            options = ExportOptions("png", 128, 160, fps=8, end=1, speed=2)
            result = await self.store.export_animation(Path(folder, "poses"), options, keep_view=False)
            frames = sorted(result.glob("*.png"))
            self.assertEqual(len(frames), 4)
            with Image.open(frames[0]) as first, Image.open(frames[-1]) as last:
                self.assertEqual(first.size, (128, 160))
                self.assertIsNotNone(first.getchannel("A").getbbox())
                self.assertNotEqual(first.tobytes(), last.tobytes())
            self.assertEqual(self.store.state.busy, "")

    async def test_motions_change_the_arms(self):
        store, doc = self.store, self.doc
        self.assertEqual(doc.part_opacities("", 0), {"PartArmA": 1.0, "PartArmB": 0.0})
        name = next(m["name"] for m in doc.session.motion_catalog() if str(m["entry"].get("File")).endswith("Hiyori_m06.motion3.json"))
        store.select_animation(name)
        self.assertEqual(doc.part_opacities(name, 1), {"PartArmA": 0.0, "PartArmB": 1.0})
        arms = {d["id"]: d["opacity"] for d in doc.mesh()["drawables"] if d["parent_part_id"] == "PartArmA"}
        self.assertEqual(set(arms.values()), {0.0})

    async def test_texture_beside_the_model(self):
        doc, store = self.doc, self.store
        store.set_task(TEXTURES)
        drawable = next(d for d in doc.drawables if d["texture_index"] == 1)
        a, b, c = (drawable["uvs"][i] for i in drawable["indices"][:3])
        doc.show_page(1)
        doc.click_sheet(sum(p[0] for p in (a, b, c)) / 3, 1 - sum(p[1] for p in (a, b, c)) / 3)
        self.assertEqual(len(doc.state.selection), 1)
        self.assertEqual((doc.sheet().page, len(doc.sheet().chosen) > 0), (1, True))
        doc.click_sheet(0.999, 0.999)
        self.assertEqual(doc.state.selection, ())
        self.assertEqual(doc.look.progress()[0], 1)

    async def test_every_window_size(self):
        """The player keeps its place in the page, or its process would start again."""
        store, places = self.store, set()
        for size in SIZES:
            self.shell.state.layout = LayoutState(*size)
            for task in TASKS:
                store.set_task(task)
                self.assertIn("Hiyori", await self.texts(), (size, task))
                places.add(place(self.page.views[0], lambda c: c is store.player))
            for opened in (False, True):
                self.shell.show_panel(opened)
                await self.texts()
                places.add(place(self.page.views[0], lambda c: c is store.player))
        store.set_task(TEXTURES)
        await self.texts()
        for size in ((400, 600), (900, 500), (900, 400)):
            # Not kept in a variable: what the page has let go of must be free to go.
            next(c.on_size_change for c in walk(self.page.views[0]) if isinstance(c, ft.Stack) and c.on_size_change)(
                SimpleNamespace(width=size[0], height=size[1]))
            await self.texts()
            gc.collect()
            self.assertIs(store.player.page, self.page, size)
        self.assertEqual(len(places), 1, places)
        self.assertNotIn(None, places)

    async def test_way_through_a_psd(self):
        """Export, paint, write back, compare: every step is drawn."""
        doc, store = self.doc, self.store
        store.set_task(TEXTURES)
        doc.select([d["id"] for d in doc.drawables if d["texture_index"] == 1][:2])
        self.assertIn(tr("Export a PSD", "导出分层 PSD", ""), await self.texts())
        psd = await doc.look.export_psd(PsdExport("arm", mode=COMPONENTS, selected=True))
        self.assertEqual(doc.look.progress()[:1], (PAINT,))
        self.assertTrue(any(tr("not changed yet", "尚未修改", "") in t for t in await self.texts()))
        doc.watch()
        os.utime(psd, (time.time() + 5, time.time() + 5))  # as if a painting program had saved it
        doc.watch()
        self.assertEqual(doc.look.progress()[0], WRITE_BACK)
        self.assertTrue(any(tr("changes saved", "已保存修改", "") in t for t in await self.texts()))
        os.utime(psd)
        outcome = await doc.look.write_back([psd], "painted")
        step, _psd, version = doc.look.progress()
        self.assertEqual((step, version.token), (DONE, outcome.token))
        self.assertTrue(any("painted" in t for t in await self.texts()))

    async def test_another_player_when_the_stage_changes(self):
        """The old one stays until the new one shows, and keeps its place in the page."""
        store = self.store
        old = store.player
        with patch("app.ui.stores.editor_live2d.EditorLive2D", lambda *a, **k: Player(k["width"], k["height"])), \
                patch("app.ui.stores.editor.REFIT_QUIET", 0.01):
            store.stage_resized(400, 700)
            async with asyncio.timeout(3):
                while store.player is old:
                    await asyncio.sleep(.01)
        self.assertEqual((store.players[0], store.player.height), (old, 700))
        store._ready(SimpleNamespace(control=store.player, data={"expressions": []}), store._generation)
        self.assertEqual(store.players, [None, store.player])

    async def test_failed_resize_keeps_the_last_player_and_allows_a_retry(self):
        store, doc = self.store, self.doc
        original = store.player
        original.info = {"expressions": ["Smile"]}
        doc.set_parameter("ParamAngleX", 15)
        store.zoom(1.5)
        with patch("app.ui.stores.editor_live2d.EditorLive2D", lambda *a, **k: Player(k["width"], k["height"])), \
                patch("app.ui.stores.editor.REFIT_QUIET", 0.01):
            store.stage_resized(400, 700)
            async with asyncio.timeout(3):
                while store.player is original:
                    await asyncio.sleep(.01)
            failed = store.player
            self.assertIsNot(failed, original)
            store._failed(SimpleNamespace(control=failed, data="load failed"), store._generation)
            self.assertIs(store.player, original)
            self.assertIs(doc.player, original)
            self.assertEqual(store.players, [original, None])
            self.assertEqual(original.sent["set_pose"][0]["ParamAngleX"], 15)
            self.assertEqual(original.sent["set_view"][0], 1.5)
            self.assertEqual(doc.state.expressions, ("Smile",))
            store.stage_resized(400, 730)
            async with asyncio.timeout(3):
                while store.player is original:
                    await asyncio.sleep(.01)
            self.assertEqual(store.player.height, 730)
            store._ready(SimpleNamespace(control=store.player, data=original.info), store._generation)
            self.assertEqual(store.players, [None, store.player])
            store._failed(SimpleNamespace(control=failed, data="late failure"), store._generation)
            self.assertEqual(store.player.height, 730)
            self.assertEqual(doc.active_values(), {"ParamAngleX": 15})

    async def test_skins(self):
        doc, look = self.doc, self.doc.look
        self.store.set_task(TEXTURES)
        doc.select([next(d["id"] for d in doc.drawables if d["texture_index"] == 1)])
        self.assertEqual(look.texture, 1)
        before = doc.sheet_data()[1]
        self.assertTrue(doc.sheet().chosen)
        look.replace_texture(HIYORI.parent / "Hiyori.2048/texture_00.png")
        self.assertNotEqual(doc.sheet_data()[1], before)
        self.assertEqual(self.store.player.sent["replace_texture"][0], 1)
        self.assertTrue(look.capture("Odd"))
        found = await look.inspect(HIYORI)
        self.assertTrue(found["automatic_mapping"])
        self.assertTrue(look.import_skin(HIYORI, "Again", None))
        self.assertEqual([s["name"] for s in look.skins()], [tr("Original", "原始", ""), "Odd", "Again"])
        self.assertEqual(doc.sheet_data()[1], before)
        look.apply(look.skins()[1]["id"])
        look.rename(look.skins()[1]["id"], "Stranger")
        self.assertIn("Stranger", await self.texts())
        look.remove(look.skins()[1]["id"])
        self.assertEqual(len(look.skins()), 2)

    async def test_changes_outlive_a_lost_tab(self):
        store = self.store
        self.doc.select_parameter("ParamAngleX")
        store.set_frames([{"time": 0.0, "value": 7.0}])
        identity = store._identity
        await store.abandon()
        self.assertIsNone(store.doc)
        self.assertEqual(len(await store.recovery_points()), 1)
        store.recovery.dismiss(identity)

    async def test_copy_and_recovery_restore_cursor_without_reviving_released_or_preview_values(self):
        store, doc = self.store, self.doc
        store.create_animation("Wave", 1.0)
        doc.select_parameter("ParamAngleX")
        store.set_frames([{"time": 0.0, "value": 7.0}, {"time": 0.625, "value": -3.0}])
        doc.set_parameter("ParamAngleX", 21)
        store.locate(0.625)
        doc.adopt_preview(LivePlayback(0.625, 0.5, True, "", False, False, False, (("ParamAngleZ", 11.0),), True))
        doc.set_parameter("ParamAngleY", -8)
        self.assertEqual(set(doc.active_values()), {"ParamAngleZ", "ParamAngleY"})
        store.state.speed = 0.5
        store.set_range(0.25, 0.85)
        await store._save_recovery(force=True)
        record = (await store.recovery_points())[0]

        def check_restored():
            reopened = store.doc
            self.assertEqual(store.state.animation, reopened.preview_keys(edited=False)["Wave[0]"])
            self.assertEqual((store.time, store.state.play_range, store.state.speed), (0.625, (0.25, 0.85), 0.5))
            self.assertEqual((reopened.state.parameter, store.state.key), ("ParamAngleX", 1))
            self.assertEqual(reopened.active_values(), {"ParamAngleY": -8.0})
            self.assertEqual(reopened.pose(store.state.animation, store.time)["ParamAngleX"], -3.0)
            self.assertFalse(reopened.state.mirrored)

        with tempfile.TemporaryDirectory() as folder, patch("app.ui.stores.editor_live2d.EditorLive2D", lambda *a, **k: Player()):
            plain = doc.export_model(Path(folder) / "plain")
            self.assertFalse((plain.parent / "lpk_live2d_editor.json").exists())
            self.assertNotIn("editor_timeline", plain.read_text())
            target = await store.save_copy(Path(folder))
            store.state.speed = 1.0
            self.assertTrue(await store.open(target / "model.json"), store.state.error)
            check_restored()
            self.assertFalse(store.state.dirty)
            store.state.speed = 1.5
            self.assertTrue(await store.restore(record), store.state.error)
            check_restored()
            self.assertTrue(store.state.dirty)

    async def test_invalid_cursor_cannot_apply_an_old_pose_to_another_motion(self):
        store, doc = self.store, self.doc
        doc.set_parameter("ParamAngleX", 20)
        with tempfile.TemporaryDirectory() as folder, patch("app.ui.stores.editor_live2d.EditorLive2D", lambda *a, **k: Player()):
            target = await store.save_copy(Path(folder))
            manifest = target / "lpk_live2d_editor.json"
            state = json.loads(manifest.read_text())
            for invalid in ({"motion": ["bad"]}, {"motion": "gone[3]"},
                            {"time": -1, "speed": True, "range": [None, 4], "parameter": {}, "selected": True},
                            {"held": [{}, "invalid"], "range": [0.4, 0.3]}):
                bad = dict(state, editor_timeline={**state["editor_timeline"], **invalid})
                manifest.write_text(json.dumps(bad))
                self.assertTrue(await store.open(target / "model.json"), store.state.error)
                self.assertFalse(store.doc.active_values())
                self.assertIsNone(store.state.play_range)
                self.assertEqual(store.time, 0)
            del state["editor_timeline"]
            manifest.write_text(json.dumps(state))
            self.assertTrue(await store.open(target / "model.json"), store.state.error)
            self.assertEqual(store.doc.active_values(), {"ParamAngleX": 20.0})

    async def test_damaged_optional_preview_settings_keep_valid_pose_values(self):
        store, doc = self.store, self.doc
        doc.set_parameter("ParamAngleX", 20)
        with tempfile.TemporaryDirectory() as folder, patch("app.ui.stores.editor_live2d.EditorLive2D", lambda *a, **k: Player()):
            target = await store.save_copy(Path(folder))
            manifest = target / "lpk_live2d_editor.json"
            state = json.loads(manifest.read_text())
            state.update(pose_parameters={"ParamAngleX": "12.5", "ParamAngleY": None, "ParamAngleZ": True,
                                          "ParamBodyAngleX": "inf", "ParamEyeLOpen": 10**350},
                         preview_part_opacity=None, preview_drawable_visibility=["bad"],
                         preview_drawable_opacity={"unknown": "bad"})
            manifest.write_text(json.dumps(state))
            self.assertTrue(await store.open(target / "model.json"), store.state.error)
            self.assertEqual(store.doc.active_values(), {"ParamAngleX": 12.5})
            self.assertEqual(store.doc.session.parameter_overrides, {"ParamAngleX": 12.5})
            self.assertFalse(store.doc.session.part_overrides)
            self.assertFalse(store.doc.session.drawable_visibility_overrides)
            self.assertFalse(store.doc.session.drawable_opacity_overrides)
            state.update(editor_timeline=[], pose_parameters={"ParamAngleX": 12.5})
            manifest.write_text(json.dumps(state))
            self.assertTrue(await store.open(target / "model.json"), store.state.error)
            self.assertFalse(store.doc.active_values())
            state.update(pose_parameters=None)
            manifest.write_text(json.dumps(state))
            self.assertTrue(await store.open(target / "model.json"), store.state.error)
            self.assertFalse(store.doc.session.parameter_overrides)

    async def test_unchanged_recovery_is_checked_once_per_interval(self):
        self.doc.set_parameter("ParamAngleX", 10)
        await self.store._save_recovery(force=True)
        self.store._recovery_at = float("-inf")
        with patch.object(self.doc, "timeline_state", wraps=self.doc.timeline_state) as snapshot:
            await self.store._save_recovery()
            await self.store._save_recovery()
            snapshot.assert_called_once()
            await self.store._save_recovery(force=True)
            self.assertEqual(snapshot.call_count, 2)

    async def test_save_and_recover(self):
        import tempfile

        store = self.store
        self.doc.select_parameter("ParamAngleX")
        store.set_frames([{"time": 0.0, "value": 7.0}])
        await store._save_recovery(force=True)
        self.assertEqual(store.state.recovery_error, "")
        record = (await store.recovery_points())[0]
        with tempfile.TemporaryDirectory() as folder:
            target = await store.save_copy(Path(folder))
            self.assertFalse(store.state.dirty)
            self.assertEqual(await store.recovery_points(), [])  # not needed any more
            with patch("app.ui.stores.editor_live2d.EditorLive2D", lambda *a, **k: Player()):
                self.assertTrue(await store.open(target / "model.json"), store.state.error)
                self.assertFalse(store.state.dirty)
                self.assertEqual(self.store.frames()[0]["value"], 7.0)
                self.assertTrue(await store.restore(record), store.state.error)
        self.assertTrue(store.state.dirty)
        self.assertEqual(store.doc.session.keyframes(store.state.animation, "ParamAngleX")[0]["value"], 7.0)


@unittest.skipUnless(SPINEBOY.is_file() and anim.available("spine", family="3.8"), "needs the sample model and the Spine 3.8 runtime")
class SpineEditorTest(CameraChecks, PageCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.store = self.shell.editor
        self.shell.select(routes.EDITOR)
        self.store.stage_resized(400, 560)
        with patch("app.ui.stores.editor_spine.EditorSpine", lambda *a, **k: Player()):
            await self.store.open(SPINEBOY)
        self.assertEqual(self.store.state.error, "")
        self.doc, self.player = self.store.doc, self.store.player
        self.player.state = {"skin": "default"}
        self.store._ready(SimpleNamespace(control=self.player, data={}), self.store._generation)
        self.store.select_animation("walk")
        self.renderer = EditorSpine(self.doc.src, animation="walk", loop=False, width=400, height=560)

    async def asyncTearDown(self):
        self.store._ticker.cancel()
        await self.store.close_model()
        await super().asyncTearDown()

    async def test_rig_visibility_focus_and_constraint_history(self):
        from app.core.spine_rig import Rig

        store, doc = self.store, self.doc
        doc.select("slot", "goggles")
        doc.toggle_hidden()
        before = doc.signature()
        rename = Rig(doc.session)
        rename.rename("slot", "goggles", "shades")
        self.assertTrue(store.edit(doc.apply_rig, rename))
        self.assertEqual(doc.state.hidden, ("shades",))
        self.assertEqual(doc.state.name, "shades")
        self.assertEqual(self.player.sent["hide_slots"], (("shades",),))
        store.undo()
        self.assertEqual(doc.state.name, "goggles")
        self.assertEqual(doc.state.hidden, ("goggles",))
        self.assertEqual(doc.signature(), before)
        store.undo()
        self.assertEqual(doc.state.hidden, ())
        store.redo()
        store.redo()
        self.assertEqual(doc.state.name, "shades")
        self.assertEqual(doc.state.hidden, ("shades",))
        insert = Rig(doc.session)
        insert.add_bone("lever", "root", length=20.)
        insert.add_bone("handle", "root", x=15.)
        insert.add_ik("tool", "lever", "handle")
        self.assertTrue(store.edit(doc.apply_rig, insert))
        binding = doc.state.constraint
        self.assertEqual(binding.name, "tool")
        self.assertIn(binding, doc.constraints)
        store.undo()
        self.assertNotIn(binding, doc.constraints)
        self.assertEqual(doc.state.name, "shades")
        self.assertIsNone(doc.state.constraint)
        store.redo()
        self.assertIn(binding, doc.constraints)
        self.assertEqual(doc.state.constraint, binding)
        self.assertEqual(doc.selected_bone(), "lever")

    def on_stage(self, bone: str, part: float = 0.5) -> tuple[float, float]:
        """A point of the stage on a bone."""
        state, item = self.player.state, self.doc.session.bone(bone)
        x, y, a, _b, c, _d, _active = state["bones"][self.doc.session.document["bones"].index(item)]
        length = item.get("length", 0) * part
        sx, sy, tx, ty = state["projection"]
        return 200 + ((x + a * length) * sx + tx) * 200, 280 - ((y + c * length) * sy + ty) * 280

    async def test_bones_slots_and_history(self):
        store, doc = self.store, self.doc
        async with self.renderer.session() as session:
            async def render(*commands):
                self.player.state = (await session.frame(0, *commands)).state

            store.seek(0.3)
            await render(("seek", 0.3))
            keys = len(doc.session.get_bone_track("walk", "head", "rotate")["keyframes"])
            doc.toggle_bones()
            x, y = self.on_stage("head")
            store.drag_start(x, y)
            store.drag_move(x + 30, y + 5, 0, 0)
            name, values = self.player.sent["pose_bone"]
            self.assertEqual((name, list(values)), ("head", ["rotation"]))
            await render(("bone", name, values))
            held = self.player.state["bones"]
            store.drag_end()
            self.assertEqual((doc.track("walk").key, store.state.track), (("head", "rotate"), doc.track("walk").label))
            self.assertIn("load_document", self.player.sent)
            self.assertGreaterEqual(len(store.frames()), keys)
            # The key shows exactly what the drag did.
            await render(("document", []), ("animation", "walk", False, 0), ("seek", 0.3))
            for a, b in zip(held, self.player.state["bones"], strict=True):
                for u, v in zip(a, b, strict=True):
                    self.assertAlmostEqual(u, v, delta=0.01)
            # Hiding a slot is a step of the same history, but no change of the model.
            doc.toggle_bones()
            frame = await session.frame(0, ("hit", x, y))
            slots = next(data["slots"] for kind, data in frame.events if kind == "hit")
            self.assertIn("head", slots)
            doc.select(SLOT, slots[0])
            doc.solo()
            self.assertEqual(len(doc.state.hidden), len(doc.session.document["slots"]) - 1)
            store.undo()
            self.assertEqual((doc.state.hidden, store.state.dirty, store.state.can_redo), ((), True, True))
            store.undo()
            self.assertEqual((store.state.dirty, store.state.can_undo), (False, False))
            store.redo()
            store.redo()
            self.assertEqual((store.state.dirty, store.state.can_redo, len(doc.state.hidden) > 1), (True, False, True))

    async def test_constraint_keys_setup_group_edit_and_selection(self):
        store, doc = self.store, self.doc
        ref = next(r for r in doc.constraints if r.kind == "ik" and r.name == "aim-ik")
        await self.texts()
        button = next(c for c in walk(self.page.views[0]) if c.key == "constraints")
        button.on_click(None)
        doc.select_constraint(ref)
        store.seek(.2)
        doc.change_constraint("mix", .75)
        doc.change_constraint("bendPositive", False)
        self.assertEqual(store.track.key, ref)
        self.assertEqual(store.frames()[0]["mix"], .75)
        self.assertFalse(store.frames()[0]["bendPositive"])
        await self.texts()
        self.assertTrue(any(isinstance(c, ft.Dropdown) and str(c.key).startswith("constraint:") for c in walk(self.page.views[0])))
        store.curve.isolate("softness")
        self.assertEqual(store.curve.channels, ("softness",))
        other = doc.curve_track(("head", "rotate"))
        keys = doc.frames("walk", other)
        self.assertTrue(store.keys.apply([store.track, other], (0., store.duration), "offset", .1))
        self.assertAlmostEqual(store.frames()[0]["mix"], .85)
        self.assertAlmostEqual(doc.frames("walk", other)[0]["angle"], keys[0]["angle"] + .1)
        store.undo()
        self.assertEqual(store.frames()[0]["mix"], .75)
        self.assertEqual(doc.frames("walk", other), keys)
        store.select_animation("")
        doc.change_constraint("mix", .25)
        self.assertEqual(ref.setup_values(doc.session)["mix"], .25)
        store.undo()
        self.assertEqual(ref.setup_values(doc.session)["mix"], 0.)
        store.select_animation("walk")
        doc.select_constraint(ref)
        store.locate(.2)
        with tempfile.TemporaryDirectory() as folder, patch("app.ui.stores.editor_spine.EditorSpine", lambda *a, **k: Player()):
            saved = await store.save_copy(Path(folder))
            self.assertTrue(await store.open(saved / "spineboy-pro.json"), store.state.error)
            self.assertEqual(store.track.key, ref)
            self.assertFalse(store.frames()[0]["bendPositive"])
            self.assertEqual(store.state.key, 0)
        store.doc.select(BONE, "head")
        self.assertIsNone(store.doc.state.constraint)

    async def test_slots_setup_and_atlas(self):
        store, doc = self.store, self.doc
        store.seek(0.5)
        doc.select(SLOT, "goggles")
        doc.set_attachment(None)
        self.assertEqual(doc.slot_keys("goggles"), [{"time": 0.5, "name": None}])
        self.assertIsNone(doc.attachment("goggles"))
        order = doc.draw_order()
        doc.move_slot(-2)
        self.assertEqual(doc.draw_order().index("goggles"), order.index("goggles") - 2)
        store.select_animation("")
        self.assertEqual((store.state.animation, store.duration, self.player.sent["set_animation"]), ("", 0.0, (SETUP,)))
        self.assertEqual((doc.attachment("goggles"), doc.draw_order()), ("goggles", order))
        doc.select(BONE, "head")
        doc.set_setup("x", 50.0)
        self.assertEqual(doc.session.bone("head")["x"], 50.0)
        region = doc.region_of("goggles")
        self.store.set_task(TEXTURES)
        doc.select(REGION, doc.region_key(region))
        self.assertEqual((region["name"], doc.targets()), ("goggles", ["goggles"]))
        sheet = doc.sheet()
        (left, top), _b, (right, bottom), _d = sheet.chosen[0]
        doc.select(BONE, "head")
        doc.click_sheet((left + right) / 2, (top + bottom) / 2)
        self.assertEqual((doc.state.kind, doc.targets()), (REGION, ["goggles"]))
        store.set_task(PARTS)
        self.assertEqual((doc.state.kind, doc.state.name), (SLOT, "goggles"))
        store.set_task(TEXTURES)
        self.assertEqual(doc.region()["name"], "goggles")
        picture = Path(self.doc.session.workspace) / "new.png"
        doc.region_image(region).transpose(0).save(picture)
        self.player.sent.clear()
        if doc.replace_region(region, picture):  # its shape mirrored still fits the region
            self.assertEqual(self.player.sent["load_document"], ({"spineboy.png"},))
        store.select_animation("walk")
        doc.set_tool(TRANSLATE)
        self.assertTrue(await self.texts())

    async def test_spine_bulk_edit_preserves_other_channels_and_history(self):
        store, doc = self.store, self.doc
        tracks = list(doc.curve_tracks("walk"))
        self.assertGreater(len(tracks), 2)
        before = doc.signature()
        frames = [doc.frames("walk", t) for t in tracks[:3]]
        self.assertTrue(store.keys.apply(tracks[:2], (0, store.duration), "delete"))
        self.assertEqual([doc.frames("walk", t) for t in tracks[:3]], [[], [], frames[2]])
        store.undo()
        self.assertEqual(doc.signature(), before)
        store.redo()
        self.assertEqual(doc.frames("walk", tracks[0]), [])
        store.undo()
        with self.assertRaises(ValueError):
            doc.set_tracks("walk", [(tracks[0], []), (tracks[1], [{"time": -1}])])
        self.assertEqual(doc.signature(), before)

    async def test_spine_cursor_survives_look_copy_and_recovery(self):
        store, doc = self.store, self.doc
        doc.select_track(*doc.tracks("walk")[0])
        store.locate(store.frames()[1]["time"])
        state = SpinePlayback(store.time, 0.5, True, True, (0.03, 0.25), False, mixer=(Overlay("run", .3),))
        store.adopt("walk", Viewport(1.2, .1, 0), "default", spine=state)
        self.assertEqual(doc.preview_state(), state)
        self.assertTrue(doc.state.mirrored)
        doc.set_duration(2.5)
        selected = store.track.key, store.state.key, store.time
        self.assertIsNotNone(selected[1])
        await store._save_recovery(force=True)
        record = (await store.recovery_points())[0]
        with tempfile.TemporaryDirectory() as folder, patch("app.ui.stores.editor_spine.EditorSpine", lambda *a, **k: Player()):
            saved = await store.save_copy(Path(folder))
            self.assertTrue(await store.open(saved / "spineboy-pro.json"), store.state.error)
            self.assertEqual(store.doc.preview_state(), replace(state, mirrored=False))
            self.assertEqual((store.track.key, store.state.key, store.time), selected)
            self.assertTrue(await store.restore(record), store.state.error)
            self.assertEqual(store.doc.preview_state(), replace(state, mirrored=False))
            self.assertEqual((store.track.key, store.state.key, store.time), selected)
            self.assertTrue(store.state.dirty)
            store.adopt("", Viewport(), spine=SpinePlayback(0, 1, True, setup=True))
            self.assertEqual(store.state.animation, "")
            self.assertIsNone(store.state.play_range)

    async def test_spine_pose_is_clean_and_has_the_setup_and_mirror(self):
        store, doc = self.store, self.doc
        doc.toggle_bones()
        store.select_animation("")
        doc.select(SLOT, "goggles")
        opt = ExportOptions("pose", 233, 311)
        with tempfile.TemporaryDirectory() as folder:
            original = await store.export_animation(Path(folder, "setup.png"), opt, keep_view=True)
            doc.set_mirrored(True)
            flipped = await store.export_animation(Path(folder, "mirror.png"), opt, keep_view=True)
            with Image.open(original) as a, Image.open(flipped) as b:
                self.assertIsNotNone(a.getbbox())
                # Opposite triangle winding can round an edge by a pixel.
                import numpy as np
                flip = np.asarray(a.transpose(Image.Transpose.FLIP_LEFT_RIGHT), dtype=float)
                self.assertLess(abs(flip - np.asarray(b)).mean(), 0.2)
                async with EditorSpine(doc.src, animation=SETUP, width=233, height=311, pixel_ratio=1).session() as session:
                    reference = await session.frame(0, ("skin", "default"), ("seek", 0.0))
                    assert_render(self, a, reference.image())

    async def test_marked_loop_reports_events_across_both_edges(self):
        actor = EditorSpine(self.doc.src, atlas=self.doc.atlas, animation="walk", width=100, height=120)
        async with actor.session() as session:
            first = await session.frame(0, ("play_window", [0, .5], True), ("seek", .4))
            self.assertFalse([e for e in first.events if e[0] == "animation_event" and e[1]["time"] > 0])
            twice = await session.frame(.65)
            self.assertAlmostEqual(twice.state["time"], .05, places=5)
            self.assertEqual([round(v["time"], 4) for k, v in twice.events if k == "animation_event"], [.4333, 0, .4333, 0])
            self.assertEqual(twice.state["loops_crossed"], 2)
            head = await session.frame(.25, ("play_window", [.38, .6], True), ("seek", .5))
            self.assertEqual([round(v["time"], 4) for k, v in head.events if k == "animation_event"], [.4333])
            self.assertAlmostEqual(head.state["time"], .53)
            no_jump = await session.frame(0, ("seek", .38))
            self.assertFalse([e for e in no_jump.events if e[0] == "animation_event"])
            length = first.state["duration"]
            end = await session.frame(length, ("play_window", [0, length], False))
            paused = await session.frame(0)
            self.assertTrue(end.state["completed"])
            self.assertFalse([e for e in end.events if e[0] == "animation_event" and not e[1]["time"]])
            self.assertEqual(end.state["time"], paused.state["time"])
            assert_render(self, end.image(), paused.image())

    async def test_spine_range_and_setup_in_native_renderer(self):
        actor = EditorSpine(self.doc.src, atlas=self.doc.atlas, animation="walk", width=210, height=260, inspect_pose=False)
        actor.hide_slots(["goggles"])
        actor.outline_slots(["goggles"])
        actor.set_play_window((.1, .3), loop=True)
        self.assertEqual(actor.clone()._changes(), [("hide_slots", ["goggles"])])
        async with actor.session() as session:
            first = await session.frame(0, *actor._changes(), ("seek", .25))
            self.assertNotIn("bones", first.state)
            self.assertIn("goggles", first.state["hidden_slots"])
            self.assertAlmostEqual((await session.frame(.47)).state["time"], .12, places=5)
            end = await session.frame(.4, ("play_window", [.1, .3], False))
            self.assertTrue(end.state["completed"])
            self.assertAlmostEqual(end.state["time"], .3, places=4)
            setup = await session.frame(0, ("play_window", None, True), ("setup_pose",))
            self.assertIsNone(setup.state["animation"])
            self.assertIn("goggles", setup.state["hidden_slots"])
            self.assertEqual((await session.frame(0, ("animation", "walk", True))).state["animation"], "walk")

    async def test_saved_copy_and_plain_model(self):
        store, doc = self.store, self.doc
        doc.set_duration(3.0)
        self.assertEqual(store.duration, 3.0)
        model = doc.export_model(doc.session.workspace.parent / f"{doc.session.workspace.name}-plain")
        self.addCleanup(shutil.rmtree, model.parent)
        self.assertTrue(store.state.dirty and doc.dirty)
        self.assertFalse((model.parent / "lpk_spine_editor.json").exists())
        saved = await store.save_copy(model.parent)
        self.assertTrue((saved / "lpk_spine_editor.json").is_file())
        self.assertFalse(store.state.dirty)


if __name__ == "__main__":
    unittest.main()
