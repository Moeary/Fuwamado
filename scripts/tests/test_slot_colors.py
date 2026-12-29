"""Spine slot color keys preserve existing interpolation and render in their original runtime."""
import json
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from render_checks import assert_render

from app.presentation import slot_colors as colors
from app.spine import EditorSpine
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_session import SpineEditorSession


class SlotColorsTest(unittest.TestCase):
    def model(self, version, tracks):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name, "slot.json")
        data = {"skeleton": {"spine": version}, "bones": [{"name": "root"}], "slots": [{"name": "Shirt", "bone": "root"}],
                "animations": {"A": {"slots": {"Shirt": {**tracks, "attachment": [{"time": 2, "name": None}]}}}}}
        path.write_text(json.dumps(data))
        session = SpineEditorSession.open(path)
        self.addCleanup(session.close)
        return session

    def test_separate_alpha_never_changes_rgb(self):
        rgb = [{"color": "4400ee", "curve": [.2, .2, .8, .4] * 3}, {"time": 1, "color": "cc88ff"}]
        doc = self.model("4.2.22", {"rgb": rgb})
        args = doc, "Shirt", "A"
        before = colors.color(colors.values_at(*args, .5))
        trial = colors.key(*args, .5, "00000080", mode="alpha")
        self.assertEqual(trial.preview(doc)["animations"]["A"]["slots"]["Shirt"]["alpha"][0]["time"], .5)
        self.assertFalse(doc.can_undo or doc.dirty)
        trial.commit(doc)
        self.assertEqual(colors.tracks(*args)["rgb"], rgb)
        self.assertEqual(colors.color(colors.values_at(*args, .5)), before[:6] + "80")
        colors.key(*args, .8, "#ff00ff44").commit(doc)
        self.assertEqual(set(colors.tracks(*args)), {"alpha", "rgb"})
        self.assertEqual(colors.color(colors.values_at(*args, .8)), "ff00ff44")
        doc.undo()
        colors.remove(*args, "alpha", .5).commit(doc)
        self.assertEqual(colors.tracks(*args), {"rgb": rgb})
        self.assertIn("attachment", doc.document["animations"]["A"]["slots"]["Shirt"])

    def test_legacy_and_dual_color(self):
        doc = self.model("3.8.71", {"twoColor": [
            {"light": "ffffffff", "dark": "123456", "curve": .2, "c2": 0, "c3": .8, "c4": 1},
            {"time": 1, "light": "606060ff", "dark": "123456"}]})
        args = doc, "Shirt", "A"
        colors.key(*args, .4, "66332280", mode="alpha").commit(doc)
        tracks = colors.tracks(*args)
        self.assertEqual(list(tracks), ["twoColor"])
        first, new, end = tracks["twoColor"]
        self.assertEqual(new["dark"], "123456")
        self.assertIsInstance(first["curve"], float)
        self.assertEqual(new["light"][-2:], "80")
        self.assertEqual(end["time"], 1)
        colors.key(doc, "Shirt", "", 0, "#11004480").commit(doc)
        self.assertEqual(doc.slot("Shirt")["color"], "11004480")
        doc.undo()
        doc.undo()
        self.assertFalse(doc.dirty)
        for text in ("#FA0", "1000000000", "", "123456az"):
            with self.assertRaises(AnimationEditingError):
                colors.key(*args, 0, text)
        self.assertFalse(doc.can_undo)


class SlotNativeTest(unittest.IsolatedAsyncioTestCase):
    async def test_alpha_zero_equals_hiding_the_slot(self):
        tested = []
        for family in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            model = ROOT / ".models" / "spine" / family / "spineboy" / "spineboy-pro.json"
            if not model.is_file() or not anim.available("spine", family=family):
                continue
            with self.subTest(family=family):
                tested.append(family)
                doc = SpineEditorSession.open(model)
                try:
                    src, _ = doc.write_preview()
                    actor = EditorSpine(src, animation="walk", loop=False, width=300, height=370, pixel_ratio=1)
                    async with actor.session() as runtime:
                        base = await runtime.frame(0, ("seek", .2))
                        hidden = await runtime.frame(0, ("hide_slots", ["goggles"]), ("seek", .2))
                        assert_render(self, hidden.image(), base.image(), changed=True)
                        colors.key(doc, "goggles", "walk", .2, "ffffff00", mode="alpha").commit(doc)
                        doc.write_preview()
                        changed = await runtime.frame(0, ("hide_slots", []), ("document", []), ("animation", "walk", False), ("seek", .2))
                        self.assertFalse([e for e in changed.events if e[0] == "error"], changed.events)
                        assert_render(self, changed.image(), hidden.image())
                finally:
                    doc.close()
        if not tested:
            self.skipTest("requires Spineboy and a matching runtime")
