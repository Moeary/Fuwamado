"""The ZIP handed to the Android wallpaper reader contains one playable model."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from isolation import isolate

isolate()

from studio.test_live2d_editor_session import make_model
from test_sequences import numbered

from app.core import android_model
from app.core.animation_render import SourceFileError
from app.studio.editor_session import SpineEditorSession
from app.studio.live2d_editor_session import Live2DEditorSession
from app.ui.stores.editor_live2d import Live2DDocument
from app.ui.stores.editor_spine import SpineDocument


class AndroidModelTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.target = self.root / "桌面-android.zip"

    def spine(self, family="4.2"):
        self.path = numbered(self.root / family, family)
        (self.path.parent / "private.txt").write_text("unrelated file")
        self.session = SpineEditorSession.open(self.path)
        self.addCleanup(self.session.close)

    def export(self, name="lights", *, method=SpineDocument.export_model, source=None, cancelled=lambda: False):
        doc = SimpleNamespace(session=self.session)
        android_model.write(self.session, lambda folder: method(doc, folder), name, self.target,
                            source=source or self.path, cancelled=cancelled)

    def test_spine_includes_only_selected_clip_and_its_atlas(self):
        for family in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            with self.subTest(family=family):
                self.spine(family)
                doc = self.session.project.document
                doc["skeleton"]["images"] = "/private/images"
                doc["animations"]["other"] = {}
                before = self.session.dirty
                self.export()
                self.assertEqual(before, self.session.dirty)
                self.assertIn("other", doc["animations"])
                with zipfile.ZipFile(self.target) as archive:
                    self.assertIsNone(archive.testzip())
                    self.assertEqual(set(archive.namelist()), {"桌面.json", "桌面.atlas", "lights.png"})
                    data = json.loads(archive.read("桌面.json"))
                    self.assertTrue(data["skeleton"]["spine"].startswith(family + "."))
                    self.assertNotIn("images", data["skeleton"])
                    self.assertEqual(list(data["animations"]), ["idle"])
                    self.assertIn("root", data["animations"]["idle"]["bones"])

    def test_mobile_cubism_parser_receives_a_normalized_motion(self):
        self.path = make_model(self.root / "source")
        self.session = Live2DEditorSession(self.path)
        self.addCleanup(self.session.close)
        self.session.create_motion("Other", 2)
        self.session.create_motion("Move", 1)
        self.session.set_keyframes("Move", "ParamAngleY", [{"time": 0, "value": -10}])
        self.export("Move", method=Live2DDocument.export_model)
        self.assertTrue(self.session.dirty)
        with zipfile.ZipFile(self.target) as archive:
            refs = json.loads(archive.read("桌面.model3.json"))["FileReferences"]
            self.assertEqual(set(archive.namelist()), {"桌面.model3.json", "model.moc3", *refs["Textures"], "idle.motion3.json"})
            self.assertEqual(refs["Motions"], {"Idle": [{"File": "idle.motion3.json"}]})
            idle = archive.read("idle.motion3.json")
            # In the native parser a number must end with a comma or a newline.
            self.assertNotRegex(idle, rb"\d[\]}]")
            curve = json.loads(idle)["Curves"][0]
            self.assertEqual(curve["Id"], "ParamAngleY")
            self.assertEqual(curve["Segments"], [0, -10, 0, 1, -10])

    def test_invalid_size_or_cancellation_preserves_the_previous_file(self):
        self.spine()
        self.target.write_bytes(b"previous")
        for budget in ("MAX_PIXELS", "MAX_PAGES", "MAX_READ", "MAX_ZIP"):
            with self.subTest(budget=budget), patch.object(android_model, budget, 0), self.assertRaises(ValueError):
                self.export()
            self.assertEqual(self.target.read_bytes(), b"previous")
        calls = iter([False, False, True])
        with self.assertRaises(InterruptedError):
            self.export(cancelled=lambda: next(calls))
        self.assertEqual(self.target.read_bytes(), b"previous")
        self.assertFalse(list(self.root.glob(".fuwamado-*")))

    def test_never_replace_an_open_archive_or_pack_a_different_directory(self):
        self.spine()
        self.target.write_bytes(b"original ZIP")
        with self.assertRaises(SourceFileError):
            self.export(source=self.target)
        with self.assertRaisesRegex(ValueError, "Invalid model export"):
            self.export(method=lambda doc, target: self.path)
        self.assertEqual(self.target.read_bytes(), b"original ZIP")

    def test_a_spine_output_name_cannot_select_the_live2d_reader(self):
        self.spine()
        self.target = self.root / "sample.model3.zip"
        self.export()
        with zipfile.ZipFile(self.target) as archive:
            self.assertIn("sample.model3-spine.json", archive.namelist())
