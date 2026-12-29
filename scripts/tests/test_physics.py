"""Physics settings, transaction safety, materialization and real Cubism output."""
import copy
import json
import math
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim

from app.core.animation_render import checked_frame
from app.live2d import EditorLive2D
from app.studio import physics_editing as rigs
from app.studio.editor_recovery import capture_recovery
from app.studio.live2d_editor_session import Live2DEditorSession

LIVE = ROOT / ".models/live2d"
HARU = LIVE / "Haru/Haru.model3.json"


@unittest.skipUnless(HARU.is_file() and anim.available("live2d"), "requires a local Haru and Cubism")
class PhysicsTest(unittest.IsolatedAsyncioTestCase):
    def open(self, model):
        session = Live2DEditorSession(model)
        self.addCleanup(session.close)
        return session

    def test_source_preserved_and_counts_rebuilt(self):
        for name in ("Haru", "Mao", "Wanko", "Hiyori"):
            model = LIVE / name / f"{name}.model3.json"
            if not model.is_file():
                continue
            with self.subTest(model=name):
                doc = self.open(model)
                data = rigs.draft(doc)
                self.assertEqual(data, rigs.original(doc))
                rigs.save(doc, data)
                self.assertFalse(doc.dirty or doc.can_undo)
                count = len(data["PhysicsSettings"])
                data["Meta"]["VertexCount"] = -1
                rigs.add_group(data, doc._parameters_by_id)
                group = data["PhysicsSettings"][-1]
                rigs.label(data, group["Id"], "Hair")
                rigs.save(doc, data)
                result = rigs.draft(doc)
                self.assertEqual(rigs.labels(result)[group["Id"]], "Hair")
                self.assertEqual(result["Meta"]["PhysicsSettingCount"], count + 1)
                self.assertEqual(result["Meta"]["VertexCount"], sum(len(g["Vertices"]) for g in result["PhysicsSettings"]))
                self.assertEqual(len(rigs.original(doc)["PhysicsSettings"]), count)
                doc.undo()
                self.assertFalse(doc.dirty)
                doc.redo()
                self.assertEqual(rigs.draft(doc), result)

    def test_malformed_rig_is_rejected(self):
        doc = self.open(HARU)
        for update in ({"Weight": 101}, {"VertexIndex": 2}, {"VertexIndex": 0}, {"Type": "Z"},
                       {"Scale": float("nan")}, {"Destination": {"Target": "Parameter", "Id": "unknown"}}):
            data = rigs.draft(doc)
            data["PhysicsSettings"][0]["Output"][0].update(update)
            with self.assertRaises(ValueError):
                rigs.save(doc, data)
            self.assertFalse(doc.dirty or doc.can_undo)

    def test_recovery_copy_and_snapshot_keep_standalone_settings(self):
        doc = self.open(HARU)
        data = rigs.draft(doc)
        data["PhysicsSettings"][0]["Vertices"][1]["Radius"] = 8.9
        data["Meta"]["VendorData"] = ["extra"]
        rigs.save(doc, data)
        with tempfile.TemporaryDirectory() as out:
            root = Path(out)
            request = doc.capture_export_snapshot()
            recovery = capture_recovery(doc, "live2d")
            direct = doc.save_copy(root / "copy")["model_path"]
            doc.undo()
            try:
                recovered = recovery.write(root / "recovered")
            finally:
                recovery.close()
            for model in (direct, recovered, request.write(root / "snapshot")):
                again = self.open(model)
                self.assertEqual(rigs.original(again), data)
                self.assertTrue(again.original_document["FileReferences"]["Physics"].endswith(".physics3.json"))
            self.assertNotEqual(rigs.original(doc), data)

    async def test_runtime_reload_matches_reopened_rig(self):
        doc = self.open(HARU)
        data = rigs.draft(doc)
        output = data["PhysicsSettings"][0]["Output"][0]
        target = output["Destination"]["Id"]
        output["Scale"] *= -.45
        edited = copy.deepcopy(data)
        rigs.save(doc, data)

        async def sample(model, changes=None):
            player = EditorLive2D(model, motion=None, width=80, height=110, pixel_ratio=1,
                                  auto_blink=False, auto_breath=False, physics=True)
            result = []
            async with player.session() as session:
                if changes:
                    await checked_frame(session, 0, ("physics_rig", json.dumps(changes)))
                for n in range(60):
                    frame = await checked_frame(session, 1 / 30, ("pose", {"ParamAngleX": math.sin(n / 8) * 28}))
                    result.append(frame.state["values"][target])
                await checked_frame(session, 0, ("physics_rig", None))
                frame = await checked_frame(session, 1 / 30, ("pose", {target: .123}))
                self.assertAlmostEqual(frame.state["values"][target], .123, places=4)
            return result

        baseline = await sample(doc.model_path)
        preview = await sample(doc.model_path, edited)
        self.assertGreater(max(abs(a - b) for a, b in zip(baseline, preview, strict=True)), .15)
        with tempfile.TemporaryDirectory() as out:
            model = doc.save_copy(Path(out) / "copy")["model_path"]
            saved = await sample(model)
            self.assertEqual(preview, saved)
