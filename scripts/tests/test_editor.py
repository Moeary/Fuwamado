"""The editor on the official samples: its stores are real, only the player is a stand-in."""
import asyncio
import gc
import os
import shutil
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from isolation import isolate

isolate()

import flet as ft
import flet_anim as anim
from pages import SIZES, PageCase, place, walk

from app.i18n import tr
from app.spine import EditorSpine
from app.studio.psd_tasks import COMPONENTS
from app.ui import routes
from app.ui.components.curve_editor import CurveEditor, Track
from app.ui.layout import LayoutState
from app.ui.stores.appearance import DONE, PAINT, WRITE_BACK, PsdExport
from app.ui.stores.editor import READY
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
        if name.startswith(("set_", "replace_", "load_", "hide_", "outline_", "draw_", "pose_", "_send")) or name in ("play", "pause", "seek", "reload"):
            return lambda *args, **kwargs: self.sent.__setitem__(name, args)
        raise AttributeError(name)


def pointer(x, y):
    return SimpleNamespace(local_position=ft.Offset(x, y))


class CurveEditorTest(unittest.TestCase):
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


@unittest.skipUnless(HIYORI.is_file() and anim.available("live2d"), "needs the sample model and the Live2D runtime")
class Live2DEditorTest(PageCase):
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

    async def test_animations(self):
        store = self.store
        count = len(self.doc.animations())
        store.create_animation("Wave", 1.0)
        self.assertEqual((store.state.animation, store.duration), ("Wave", 1.0))
        store.create_animation("Wave", 1.0)  # refused: the name is taken
        self.assertEqual(len(self.doc.animations()), count + 1)
        store.toggle_play()
        await asyncio.sleep(0.2)
        self.assertGreater(store.time, 0.05)
        store.pause()
        store.delete_animation()
        self.assertNotIn("Wave", self.doc.animations())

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
            await asyncio.sleep(0.05)
        self.assertEqual((store.players[0], store.player.height), (old, 700))
        store._ready(SimpleNamespace(control=store.player, data={"expressions": []}), store._generation)
        self.assertEqual(store.players, [None, store.player])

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
class SpineEditorTest(PageCase):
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
