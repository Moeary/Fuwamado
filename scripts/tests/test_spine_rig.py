"""Runtime parity and reference integrity after structural changes."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from PIL import ImageChops, ImageStat

from app.core.spine_geometry import setup_world
from app.core.spine_rig import Rig, constraints
from app.spine import EditorSpine
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_session import SpineEditorSession


class RigTest(unittest.TestCase):
    def setUp(self):
        self.data = {
            "bones": [{"name": "root"}, {"name": "a", "parent": "root", "x": 4, "rotation": 77, "scaleX": -1, "shearY": 8},
                      {"name": "b", "parent": "a", "shearX": 3, "x": 7},
                      {"name": "c", "parent": "root", "scaleY": -3, "x": 12, "rotation": -78}],
            "constraints": [{"type": "path", "name": "a", "bones": ["b"], "slot": "a"},
                            {"type": "transform", "name": "a", "bones": ["c"], "source": "a"},
                            {"type": "slider", "name": "a", "bone": "a"}],
            "slots": [{"name": "a", "bone": "a", "attachment": "a"}, {"name": "b", "bone": "b"}],
            "skins": [{"name": "default", "bones": ["a"], "attachments": {
                "a": {"a": {"type": "mesh", "uvs": [0, 0, 0, 1, 1, 1], "triangles": [0, 1, 2],
                            "vertices": [1, 1, 1, 1, 1, 1, 3, 1, 1, 1, 1, 2, 1, 1, 1]}},
                "b": {"a": {"type": "mesh", "source": "a", "slot": "a"},
                      "mask": {"type": "clipping", "end": "a", "vertexCount": 1, "vertices": [1, 1, 2, 0, 1]}}}}],
            "animations": {"a": {"bones": {"a": {"rotate": [{}]}}, "slots": {"a": {"attachment": [{"name": "a"}]}},
                                 "attachments": {"default": {"a": {"a": {"deform": [{"vertices": [1, 2]}]}}}},
                                 "drawOrder": [{"offsets": [{"slot": "a", "offset": 1}]}],
                                 "drawOrderFolder": [{"slots": ["a", "b"], "keys": [{"offsets": [{"slot": "a", "offset": 1}]}]}]}}}
        self.session = SimpleNamespace(_revision=0, document=self.data, project=SimpleNamespace(version="4.3.75-beta"),
                                       atlas_regions=lambda: [{"name": "outfit", "size": [12, 20]}])

    def test_namespace_boundaries(self):
        edit = Rig(self.session)
        edit.rename("bone", "a", "bone")
        edit.rename("slot", "a", "slot")
        data = edit.document
        self.assertEqual(data["slots"][0], {"name": "slot", "bone": "bone", "attachment": "a"})
        self.assertEqual(data["bones"][2]["parent"], "bone")
        self.assertEqual(data["constraints"][1]["source"], "bone")
        self.assertEqual(data["constraints"][0]["slot"], "slot")
        self.assertEqual(data["constraints"][2]["bone"], "bone")
        skin = data["skins"][0]
        self.assertEqual(skin["bones"], ["bone"])
        refs = skin["attachments"]["b"]
        self.assertEqual(refs["a"], {"type": "mesh", "source": "a", "slot": "slot"})
        self.assertEqual(refs["mask"]["end"], "slot")
        motion = data["animations"]["a"]
        self.assertIn("bone", motion["bones"])
        self.assertEqual(motion["slots"]["slot"]["attachment"][0]["name"], "a")
        self.assertIn("a", motion["attachments"]["default"]["slot"])
        self.assertEqual(motion["drawOrder"][0]["offsets"][0]["slot"], "slot")
        self.assertEqual(motion["drawOrderFolder"][0]["slots"], ["slot", "b"])
        self.assertEqual(motion["drawOrderFolder"][0]["keys"], motion["drawOrder"])
        self.assertEqual(self.data["bones"][1]["name"], "a")

    def test_reparent_and_remap_weighted_mesh_and_clipping(self):
        edit = Rig(self.session)
        before = setup_world(edit.bones, "b")
        edit.reparent("a", "c")
        after = setup_world(edit.bones, "b")
        for point in [(0, 0), (1, 1), (3, -8)]:
            for x, y in zip(before.world(point), after.world(point), strict=True):
                self.assertAlmostEqual(x, y, places=8)
        self.assertEqual(list(edit.bones), ["root", "c", "a", "b"])
        art = edit.document["skins"][0]["attachments"]
        self.assertEqual(art["a"]["a"]["vertices"][1::5], [2, 1, 3])
        self.assertEqual(art["b"]["mask"]["vertices"][1], 2)
        self.assertEqual(self.data["animations"], edit.document["animations"])

    def test_refuse_unsafe_or_ambiguous_changes(self):
        for f, args in (("rename", ("slot", "a", "b")), ("reparent", ("a", "b")), ("remove", ("slot", "a")),
                        ("remove", ("bone", "root")), ("remove", ("bone", "a")), ("add_ik", ("ik", "a", "b")),
                        ("add_bone", ("empty", "absent")), ("add_bone", ("\x00", "a"))):
            with self.subTest(f=f, args=args), self.assertRaises(AnimationEditingError):
                getattr(Rig(self.session), f)(*args)
        self.data["bones"][-1]["scaleX"] = 0.
        with self.assertRaises(AnimationEditingError):
            Rig(self.session).reparent("a", "c")
        self.data["constraints"] = []
        with self.assertRaisesRegex(AnimationEditingError, "weighted"):
            Rig(self.session).remove("bone", "c")

    def test_create_delete_chain_and_drawing(self):
        edit = Rig(self.session)
        edit.add_bone("arm", "root", length=20)
        edit.add_bone("hand", "arm", x=20, length=7)
        edit.add_slot("item", "hand", region="outfit", attachment="new")
        self.assertEqual(edit.document["skins"][0]["attachments"]["item"]["new"]["height"], 20)
        edit.add_ik("reach", "hand", "c", two=True)
        edit.rename("ik", "reach", "grab")
        self.assertEqual(edit.document["constraints"][-1]["bones"], ["arm", "hand"])
        with self.assertRaisesRegex(AnimationEditingError, "IK"):
            edit.reparent("hand", "root")
        edit = Rig(self.session)
        edit.add_slot("item", "b", region="outfit")
        edit.remove("slot", "item")
        self.assertEqual(edit.document["skins"], self.data["skins"])
        self.assertEqual(edit.document["slots"], self.data["slots"])


class RigRuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_renamed_timeline_chain_mesh_and_new_ik_roundtrip(self):
        tried = []
        for family in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            path = ROOT / ".models" / "spine" / family / "spineboy" / "spineboy-pro.json"
            if not path.exists() or not anim.available("spine", family=family):
                continue
            tried.append(family)
            with self.subTest(family=family), tempfile.TemporaryDirectory() as folder:
                doc = SpineEditorSession.open(path)
                try:
                    original = doc._signature()
                    actor = EditorSpine(doc.write_preview()[0], animation="walk", loop=False, width=260, height=310, pixel_ratio=1)
                    async with actor.session() as session:
                        before = (await session.frame(0, ("seek", .2))).image()
                        edit = Rig(doc)
                        edit.rename("bone", "head", "头")
                        edit.rename("slot", "goggles", "眼镜")
                        edit.rename("ik", next(c["name"] for k, c in constraints(edit.document) if k == "ik"), "follow")
                        edit.commit(doc)
                        doc.write_preview()
                        seek = (("document", []), ("animation", "walk", False), ("seek", .2))
                        after = (await session.frame(0, *seek)).image()
                        self.assertEqual(before.tobytes(), after.tobytes())
                        doc.undo()
                        self.assertEqual(doc._signature(), original)
                        doc.redo()
                        with self.assertRaisesRegex(AnimationEditingError, "changed"):
                            edit.commit(doc)
                        edit = Rig(doc)
                        edit.add_bone("pivot", "neck")
                        edit.reparent("头", "pivot")
                        edit.add_bone("stick", "root", length=30)
                        edit.add_bone("tip", "stick", length=20, x=30)
                        edit.add_bone("target", "root", x=50, y=10)
                        edit.add_ik("aim-tool", "tip", "target", two=True)
                        edit.commit(doc)
                        doc.write_preview()
                        posed = (await session.frame(0, *seek)).image()
                        self.assertLess(max(ImageStat.Stat(ImageChops.difference(posed, before)).mean), .01)
                        edit = Rig(doc)
                        edit.add_slot("extra", "tip", region="goggles")
                        edit.commit(doc)
                        doc.write_preview()
                        changed = (await session.frame(0, *seek)).image()
                        self.assertNotEqual(posed.tobytes(), changed.tobytes())
                    saved = doc.save_copy(Path(folder) / "copy")
                finally:
                    doc.close()
                again = SpineEditorSession.open(saved["model_path"])
                try:
                    actor = EditorSpine(again.write_preview()[0], animation="walk", loop=False, width=260, height=310, pixel_ratio=1)
                    async with actor.session() as session:
                        reopened = await session.frame(0, ("seek", .2))
                        self.assertEqual(changed.tobytes(), reopened.image().tobytes())
                finally:
                    again.close()
        if not tried:
            self.skipTest("needs a Spineboy sample and runtime")
