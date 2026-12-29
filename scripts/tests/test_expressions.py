"""Drafts, model exports, and the real expression channels."""
import json
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from studio.test_live2d_editor_session import make_model

from app.live2d import EditorLive2D
from app.studio import expression_editing as faces
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_recovery import capture_recovery
from app.studio.expression_editing import Expression, Operand
from app.studio.live2d_editor_session import Live2DEditorSession

HARU = ROOT / ".models/live2d/Haru/Haru.model3.json"


class ExpressionTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.model = make_model(self.root / "source")
        self.face = self.model.parent / "first.exp3.json"
        self.base = Expression((Operand("ParamAngleY", -7, "Add"),), .2, .45)
        self.face.write_text(json.dumps(self.base.data()))
        doc = json.loads(self.model.read_text())
        doc["FileReferences"]["Expressions"] = [{"Name": key, "File": self.face.name, "Tag": 1} for key in ("First", "Second")]
        self.model.write_text(json.dumps(doc))
        self.session = self.open(self.model)

    def open(self, model):
        session = Live2DEditorSession(model)
        self.addCleanup(session.close)
        return session

    def test_shared_source_updates_and_deletes(self):
        doc = self.session
        change = Expression((Operand("ParamAngleY", 3, "Multiply"),), .5, 1)
        self.assertEqual(faces.get(doc, "First"), self.base)
        faces.put(doc, "First", change, replace=True)
        self.assertTrue(doc.dirty)
        self.assertEqual(faces.get(doc, "Second"), self.base)
        self.assertEqual(faces.get(doc, "First"), change)
        doc.undo()
        self.assertFalse(doc.dirty)
        self.assertEqual(faces.get(doc, "First"), self.base)
        doc.redo()
        faces.remove(doc, "Second")
        faces.put(doc, "Third", self.base)
        self.assertEqual(faces.names(doc), ("First", "Third"))
        request = doc.capture_export_snapshot()
        recovery = capture_recovery(doc, "live2d")
        direct = doc.save_copy(self.root / "edited")["model_path"]
        faces.remove(doc, "Third")
        self.assertEqual(faces.names(doc), ("First",))
        try:
            recovered = recovery.write(self.root / "recovery")
        finally:
            recovery.close()
        for model in (direct, recovered, request.write(self.root / "snapshot")):
            again = self.open(Path(model))
            self.assertEqual(faces.names(again), ("First", "Third"))
            self.assertEqual(faces.get(again, "First"), change)
            self.assertEqual(faces.get(again, "Third"), self.base)
            self.assertEqual(again.original_document["FileReferences"]["Expressions"][0]["Tag"], 1)
        self.assertEqual(Expression.read(self.face), self.base)

    def test_refused_edits_are_clean(self):
        doc = self.session
        for face in (Expression(), Expression((Operand("foo", 0),)), Expression((Operand("ParamAngleY", 0, "unknown"),)),
                     Expression(self.base.rows * 2), Expression(self.base.rows, float("nan")), Expression(self.base.rows, -.1)):
            with self.subTest(face=face), self.assertRaises(AnimationEditingError):
                faces.put(doc, "Another", face)
        with self.assertRaises(AnimationEditingError):
            faces.put(doc, "First", self.base)
        self.assertFalse(doc.dirty or doc.can_undo)


@unittest.skipUnless(HARU.is_file() and anim.available("live2d"), "needs Haru and a Live2D runtime")
class NativeExpressionTest(unittest.IsolatedAsyncioTestCase):
    async def test_edit_and_restore_in_sdk(self):
        doc = Live2DEditorSession(HARU)
        self.addCleanup(doc.close)
        actor = EditorLive2D(doc.model_path, width=250, height=360, auto_blink=False, auto_breath=False, physics=False, pixel_ratio=1)
        name = "ParamAngleX"
        left = Expression((Operand(name, -20),))
        right = Expression((Operand(name, 17),))
        files = {key: str(faces.preview_file(doc, expression.data())) for key, expression in (("Left", left), ("Right", right))}

        async with actor.session() as session:
            async def value(look, library=files):
                frame = await session.frame(0, ("expression_library", library), ("expression", look), ("settle_expression",))
                self.assertFalse([e for e in frame.events if e[0] == "error"], frame.events)
                return (await session.get_parameters())[name]

            self.assertAlmostEqual(await value("Left"), -20, places=3)
            self.assertAlmostEqual(await value("Left", {"Left": files["Right"]}), 17, places=3)
            self.assertAlmostEqual(await value("Left"), -20, places=3)
            self.assertAlmostEqual(await value(["Left", "Right"]), 17, places=3)
            self.assertAlmostEqual(await value(["Right", "Left"]), -20, places=3)
            self.assertAlmostEqual(await value(None, {}), 0, places=3)
        faces.put(doc, "New", left)
        with tempfile.TemporaryDirectory() as folder:
            saved = doc.export_snapshot(Path(folder) / "saved")
            again = EditorLive2D(saved, width=250, height=360, auto_blink=False, auto_breath=False, physics=False)
            async with again.session() as session:
                await session.frame(0, ("expression", "New"), ("settle_expression",))
                self.assertAlmostEqual((await session.get_parameters())[name], -20, places=3)
