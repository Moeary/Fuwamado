"""Cubism groups, hit areas, pose3 switches, renderer hydration and snapshots."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim

from app.core.animation_render import checked_frame
from app.live2d import EditorLive2D
from app.studio import live2d_setup as setup
from app.studio.editor_recovery import capture_recovery
from app.studio.live2d_editor_session import Live2DEditorSession
from app.studio.live2d_pose import pose_groups, posed_parts

HOME = ROOT / ".models/live2d"
HARU = HOME / "Haru/Haru.model3.json"


@unittest.skipUnless(HARU.is_file() and anim.available("live2d"), "requires Haru and Cubism")
class SetupTest(unittest.IsolatedAsyncioTestCase):
    def open(self, model):
        session = Live2DEditorSession(model)
        self.addCleanup(session.close)
        return session

    def test_tolerant_loading_strict_edit_and_metadata_roundtrip(self):
        for path in HOME.glob("*/*.model3.json"):
            with self.subTest(source=path):
                draft = setup.Setup(self.open(path))
                setup.check_pose(draft.pose, draft.parts)
        doc = self.open(HARU)
        draft = setup.Setup(doc)
        before = draft.snapshot()
        for change, args in [(draft.group, ("EyeBlink", ["Missing"])), (draft.group, ("EyeBlink", ["ParamAngleX"] * 2)),
                             (draft.area, ("Head", "Body", ["HitArea"])), (draft.area, ("", "Chest", ["unavailable"])),
                             (draft.switch, (0, [draft.pose["Groups"][1][0]["Id"]])), (draft.link, (1, 0, ["missing"])),
                             (draft.link, (0, 0, [draft.pose["Groups"][0][0]["Id"]])),
                             (draft.replace_pose, ({"Groups": []},))]:
            with self.assertRaises(ValueError):
                change(*args)
            self.assertEqual(draft.snapshot(), before)
        draft.group("EyeBlink", [])
        self.assertFalse(draft.members("EyeBlink"))
        draft.group("EyeBlink", None)
        self.assertTrue(draft.members("EyeBlink"))
        draft.area("Head", "帽子", ["HitArea"])
        draft.area("Body", None, [])
        self.assertEqual(draft.areas, {"帽子": ["HitArea"]})
        draft.replace_pose({})
        draft.save()
        self.assertIsNone(json.loads(setup.descriptor(doc).read_text())["FileReferences"].get("Pose"))
        doc.undo()
        self.assertFalse(doc.dirty)

    def test_unrelated_group_edit_preserves_existing_viewer_trigger(self):
        doc = self.open(HARU)
        doc.original_document["HitAreas"][0]["Motion"] = "CustomReaction"
        draft = setup.Setup(doc)
        draft.group("LipSync", ["ParamAngleX"])
        draft.save()
        with tempfile.TemporaryDirectory() as folder:
            model = doc.save_copy(Path(folder) / "edited")["model_path"]
            self.assertEqual(json.loads(Path(model).read_text())["HitAreas"][0]["Motion"], "CustomReaction")
        doc.undo()
        self.assertEqual(doc.project.setup_fields, ())

    async def test_sdk_hits_performance_and_detached_copies(self):
        doc = self.open(HARU)
        name = "Together"
        doc.create_motion(name, 1.)
        doc.set_parameter_tracks(name, {("EyeBlink", "Model"): [{"time": 0., "value": .63}],
                                        ("LipSync", "Model"): [{"time": 0., "value": .32}]})
        before = doc._signature()
        draft = setup.Setup(doc)
        draft.group("EyeBlink", ["ParamEyeLOpen"])
        draft.group("LipSync", ["ParamAngleX"])
        draft.area("Head", "Hat", ["HitArea", "HitArea2"])
        first, second = [row["Id"] for row in draft.pose["Groups"][0]]
        draft.switch(0, [second, first])
        primary = {row["Id"] for group in draft.pose["Groups"] for row in group}
        follower = next(p for p in draft.parts if p not in primary)
        draft.link(0, 0, [follower])
        draft.replace_pose({**draft.pose, "FadeInTime": .125, "Vendor": {"style": "night"}})
        self.assertEqual(before, doc._signature())
        draft.save()
        after = doc._signature()
        self.assertNotEqual(before, after)
        expected = doc.pose_at(name, .25)
        self.assertAlmostEqual(expected["ParamAngleX"], .32)
        self.assertAlmostEqual(expected["ParamEyeLOpen"], .63)
        pose = copy.deepcopy(draft.pose)
        model = setup.descriptor(doc)
        request = doc.capture_export_snapshot()
        recovery = capture_recovery(doc, "live2d")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            direct = doc.save_copy(root / "edited")["model_path"]
            doc.undo()
            self.assertEqual(before, doc._signature())
            self.assertEqual(setup.descriptor(doc), doc.model_path)
            self.assertNotAlmostEqual(doc.pose_at(name, .25)["ParamAngleX"], .32)
            try:
                recovered = recovery.write(root / "recovered")
            finally:
                recovery.close()
            for path in (direct, recovered, request.write(root / "snapshot")):
                saved = self.open(path)
                self.assertEqual(setup.original_pose(saved), pose)
                self.assertEqual(setup.Setup(saved).areas, draft.areas)
                self.assertEqual(saved.effect_groups, {"EyeBlink": ("ParamEyeLOpen",), "LipSync": ("ParamAngleX",)})
                parts = posed_parts(pose_groups(saved.root, saved.original_document), None, 0)
                self.assertEqual([parts[i] for i in [second, first, follower]], [1., 0., 1.])
            for path in (model, direct):
                actor = EditorLive2D(path, width=128, height=230, pixel_ratio=1., physics=False,
                                     auto_blink=False, auto_breath=False, motion=None)
                async with actor.session() as renderer:
                    self.assertIn("Hat", renderer.info["hit_areas"])
                    self.assertNotIn("Head", renderer.info["hit_areas"])
                    self.assertEqual(renderer.info["lip_sync_ids"], ["ParamAngleX"])
                    await checked_frame(renderer, 0)
                    hits = [await renderer.hit_test(64, y) for y in range(10, 215, 14)]
                    self.assertTrue(any("Hat" in hit["areas"] for hit in hits))
                    if path == direct:
                        await checked_frame(renderer, 0., ("motion", name, 0, False), ("seek", .25))
                        actual = await renderer.get_parameters()
                        for k in ("ParamEyeLOpen", "ParamEyeROpen", "ParamAngleX"):
                            self.assertAlmostEqual(actual[k], expected[k], places=4)
            doc.redo()
            self.assertEqual(after, doc._signature())
            self.assertEqual(model, setup.descriptor(doc))
