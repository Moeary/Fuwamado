"""The editor on the official samples: its stores are real, only the player is a stand-in."""
import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from isolation import isolate

isolate()

import flet as ft
import flet_anim as anim
from pages import PageCase

from app.ui import routes
from app.ui.components.curve_editor import CurveEditor, Track
from app.ui.stores.editor import READY
from app.ui.stores.editor_live2d import LOOK, PARTS

MODELS = Path(__file__).resolve().parents[2] / ".models"
HIYORI = MODELS / "live2d/Hiyori/Hiyori.model3.json"


class Player(ft.Image):
    """Remembers what it was asked to show."""

    def __init__(self, width=400, height=560):
        super().__init__("x.png")
        self.width, self.height, self.sent, self.state, self._view_transform = width, height, {}, {}, None

    def __getattr__(self, name):
        if name.startswith(("set_", "replace_")) or name in ("play", "pause", "seek", "reload"):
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
        doc.set_tab(PARTS)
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

    async def test_skins(self):
        doc, look = self.doc, self.doc.look
        doc.set_tab(LOOK)
        doc.select([next(d["id"] for d in doc.drawables if d["texture_index"] == 1)])
        self.assertEqual(look.texture, 1)
        before = look.picture()
        look.replace_texture(HIYORI.parent / "Hiyori.2048/texture_00.png")
        self.assertNotEqual(look.picture(), before)
        self.assertEqual(self.store.player.sent["replace_texture"][0], 1)
        self.assertTrue(look.capture("Odd"))
        found = await look.inspect(HIYORI)
        self.assertTrue(found["automatic_mapping"])
        self.assertTrue(look.import_skin(HIYORI, "Again", None))
        self.assertEqual([s["name"] for s in look.skins()], ["Original", "Odd", "Again"])
        self.assertEqual(look.picture(), before)
        look.apply(look.skins()[1]["id"])
        look.rename(look.skins()[1]["id"], "Stranger")
        self.assertIn("Stranger", await self.texts())
        look.remove(look.skins()[1]["id"])
        self.assertEqual(len(look.skins()), 2)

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


if __name__ == "__main__":
    unittest.main()
