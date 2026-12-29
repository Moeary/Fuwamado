"""Slot order, position-preserving folders and SDK parity for overlapping regions."""
import itertools
import json
import tempfile
import unittest
from pathlib import Path

from isolation import isolate

isolate()

import flet_anim as anim
from test_sequences import COLORS, numbered

from app.core import motion_edit, spine_motion
from app.core.animation_render import checked_frame
from app.presentation import clip_edit
from app.presentation.draw_order import Draft
from app.spine import EditorSpine
from app.studio import spine_order
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_session import SpineEditorSession

SLOTS = ["r", "g", "b"]


def model(folder, family):
    path = numbered(folder, family)
    data = json.loads(path.read_text())
    data["slots"] = [{"name": s, "bone": "root", "attachment": "lamp"} for s in SLOTS]
    data["skins"][0]["attachments"] = {s: {"lamp": {"path": f"led0{i}", "width": 28, "height": 28}}
                                        for i, s in enumerate(SLOTS, 1)}
    data["animations"]["old"] = {"draworder": [{"time": .1, "offsets": [{"slot": "r", "offset": 2}]},
                                               {"time": .7}, {"time": 1.}]}
    path.write_text(json.dumps(data))
    return path


class DrawTest(unittest.IsolatedAsyncioTestCase):
    def test_sparse_codec_all_permutations(self):
        setup = list("abcdefg")
        for test in itertools.permutations(setup):
            offsets = spine_order.encode_draw_order(list(test), setup)
            self.assertEqual(spine_order.decode_draw_order({"offsets": offsets}, setup), list(test))
        self.assertEqual(spine_order.encode_draw_order(list("bcdefga"), setup), [{"slot": "a", "offset": 6}])

    def test_invalid_groups_and_draft_collisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = SpineEditorSession.open(model(Path(tmp) / "rgb", "4.3"))
            self.addCleanup(doc.close)
            for group in ({"slots": []}, {"slots": ["r", "r"]}, {"slots": ["r", "unknown"]},
                          {"slots": ["b", "g"], "keys": [{"offsets": [{"slot": "g", "offset": 1}]}]},
                          {"slots": ["b", "g"], "keys": [{"offsets": [{"slot": "r", "offset": 0}]}]}):
                group.setdefault("keys", [{"time": 0.}])
                with self.assertRaises(AnimationEditingError):
                    spine_motion.validate(doc.project, {"drawOrderFolder": [group]}, {})
            draft = Draft(doc, "old", .1)
            original = draft.preview(doc)
            for t in (.7, .7000001, 1.5, float("nan")):
                with self.assertRaises(AnimationEditingError):
                    draft.edit(draft.shift, t)
                self.assertEqual(original, draft.preview(doc))
                self.assertFalse(draft.dirty)
                self.assertEqual(draft.time, .1)
            draft.edit(draft.create_folder, ["r", "g"])
            draft.edit(draft.move, ["g"], 0)
            draft.edit(draft.release_folder)
            self.assertFalse(draft.groups)
            draft.history()
            self.assertTrue(draft.groups)
            draft.history(True)
            self.assertFalse(draft.dirty)

    async def test_native_pixels_follow_keys_and_43_folder(self):
        tested = []
        for version in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            if not anim.available("spine", family=version):
                continue
            with self.subTest(family=version), tempfile.TemporaryDirectory() as tmp:
                tested.append(version)
                directory = Path(tmp)
                doc = SpineEditorSession.open(model(directory / "rgb", version))
                self.addCleanup(doc.close)
                before = doc._signature()
                draft = Draft(doc, "lights", .15)
                draft.edit(draft.move, ["r", "g"], 0)
                self.assertEqual(draft.current, ["b", "r", "g"])
                draft.edit(draft.shift, .8, True)
                draft.edit(draft.shift, .65)
                draft.edit(draft.remove)
                draft.history()
                draft.jump(.39)
                draft.edit(draft.key, draft.base)
                self.assertEqual([k["time"] for k in draft.keys], [.15, .39, .65])
                self.assertEqual(doc._signature(), before)
                draft.commit(doc)
                self.assertTrue(doc.undo())
                self.assertEqual(doc._signature(), before)
                self.assertTrue(doc.redo())
                actions = ["lights", "old"]
                if version == "4.3":
                    doc.clone_animation("lights", "folder")
                    draft = Draft(doc, "folder", .02)
                    draft.edit(draft.create_folder, ["r", "b"])
                    draft.jump(.3)
                    draft.edit(draft.move, ["r"], 0)
                    draft.commit(doc)
                    self.assertEqual(doc.draw_order_at("folder", .5)[-1], "r")
                    clip_edit.extract(doc, "folder", "cut", .235, .935)
                    motion_edit.configure(doc, "cut", motion_edit.Timing(1., 30, False), stretch=True)
                    spine_motion.validate(doc.project, doc.project._animation("cut"), {})
                    actions.extend(["folder", "cut"])
                saved = doc.save_copy(directory / "copy")["model_path"]
                reopened = SpineEditorSession.open(saved)
                self.addCleanup(reopened.close)
                actor = EditorSpine(saved, animation=actions[0], loop=False, width=64, height=64, pixel_ratio=1)
                async with actor.session() as render:
                    for name in actions:
                        for t in (0., .07, .11, .19, .34, .48, .67, .73, .85):
                            frame = await checked_frame(render, 0., ("animation", name, False), ("seek", t))
                            order = doc.draw_order_at(name, t)
                            if name == "cut":
                                self.assertEqual(order, doc.draw_order_at("folder", .235 + t * .7))
                            self.assertEqual(order, reopened.draw_order_at(name, t))
                            self.assertEqual(frame.image().getpixel((32, 32))[:3], COLORS[SLOTS.index(order[-1])],
                                             (version, name, t, order))
        if not tested:
            self.skipTest("No native Spine library installed")
