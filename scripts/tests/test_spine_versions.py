"""Edit and reload Spine samples without losing version-specific animation data."""
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from PIL import ImageChops, ImageStat
from render_checks import assert_render

from app.core.animation_render import checked_frame
from app.presentation.clip_edit import extract
from app.spine import EditorSpine
from app.studio.editor_session import SpineEditorSession
from app.studio.spine_converter import discover_native_converter

SAMPLES = ROOT / ".models" / "spine"


class SpineVersionTest(unittest.IsolatedAsyncioTestCase):
    async def test_same_version_round_trip(self):
        tested = []
        for family in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            model = SAMPLES / family / "spineboy" / "spineboy-pro.json"
            if not model.is_file() or not anim.available("spine", family=family):
                continue
            tested.append(family)
            with self.subTest(family=family), tempfile.TemporaryDirectory() as output:
                doc = SpineEditorSession.open(model)
                try:
                    version = doc.project.version
                    source, _ = doc.write_preview()
                    actor = EditorSpine(source, animation="walk", loop=False, width=180, height=220, pixel_ratio=1)
                    async with actor.session() as session:
                        original = await session.frame(0, ("seek", .25))
                        self.assertTrue(original.state["bones"])
                        doc.set_inheritance("head", "onlyTranslation", **(
                            {"animation": "walk", "seconds": .2} if doc.keyed_inheritance else {}))
                        doc.write_preview()
                        inherited = await session.frame(0, ("document", []), ("animation", "walk", False), ("seek", .25))
                        assert_render(self, inherited.image(), original.image(), changed=True)
                        doc.key_bone_pose("walk", "head", .25, {"rotation": 80})
                        doc.write_preview()
                        edited = await session.frame(0, ("document", []), ("animation", "walk", False), ("seek", .25))
                        assert_render(self, edited.image(), original.image(), changed=True)
                    saved = doc.save_copy(Path(output) / "test")
                finally:
                    doc.close()
                again = SpineEditorSession.open(saved["model_path"])
                try:
                    self.assertEqual(again.project.version, version)
                    self.assertEqual(again.inheritance_at("head", "walk", .25), "onlyTranslation")
                    self.assertIn(.25, [k["time"] for k in again.get_bone_track("walk", "head", "rotate")["keyframes"]])
                    actor = EditorSpine(again.write_preview()[0], animation="walk", loop=False, width=180, height=220, pixel_ratio=1)
                    async with actor.session() as session:
                        reopened = await session.frame(0, ("seek", .25))
                        assert_render(self, edited.image(), reopened.image())
                finally:
                    again.close()
        if not tested:
            self.skipTest("needs a local Spineboy sample and its matching runtime")

    async def test_queued_edits_and_cut_match_the_original_clock(self):
        tested = []
        for family in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            model = SAMPLES / family / "spineboy" / "spineboy-pro.json"
            if not model.is_file() or not anim.available("spine", family=family):
                continue
            tested.append(family)
            with self.subTest(family=family):
                doc = SpineEditorSession.open(model)
                try:
                    actor = EditorSpine(doc.write_preview()[0], animation="walk", loop=False,
                                        width=190, height=210, pixel_ratio=1, inspect_pose=False)
                    duration = doc.duration("jump")
                    start, end = .133 * duration, .934 * duration
                    async with actor.session() as session:
                        extract(doc, "jump", "new", start, end, match_runtime=True)
                        doc.write_preview()
                        actor.load_document()
                        actor.set_animation("new", loop=False, mix=0.)
                        # Undo before the worker reads the first document.
                        doc.undo()
                        doc.write_preview()
                        actor.load_document()
                        actor.set_animation("walk", loop=False, mix=0.)
                        frame = await checked_frame(session, 0, *actor._take_commands())
                        self.assertEqual(frame.state["animation"], "walk")
                        doc.redo()
                        doc.set_duration("new", end - start + .25)
                        doc.write_preview()
                        actor.load_document()
                        frame = await checked_frame(session, 0, *actor._take_commands(), ("animation", "new", False))
                        self.assertAlmostEqual(frame.state["duration"], end - start + .25, places=5)
                        for t in (0, .007, .17, .53, .793):
                            a = await checked_frame(session, 0, ("animation", "jump", False), ("seek", start + t * duration))
                            b = await checked_frame(session, 0, ("animation", "new", False), ("seek", t * duration))
                            difference = ImageStat.Stat(ImageChops.difference(a.image(), b.image()))
                            self.assertLess(sum(difference.mean) / 4, .035)
                finally:
                    doc.close()
        if not tested:
            self.skipTest("needs a local Spineboy sample and its matching runtime")

    def test_binary_stays_in_family(self):
        if not discover_native_converter():
            self.skipTest("requires the bundled converter")
        samples = [p for p in SAMPLES.glob("*/spineboy/spineboy-pro.skel") if p.parents[1].name in ("3.8", "4.0", "4.1", "4.2")]
        if not samples:
            self.skipTest("needs a local binary Spineboy sample")
        for source in samples:
            with self.subTest(model=source):
                session = SpineEditorSession.open(source)
                try:
                    self.assertTrue(session.project.version.startswith(source.parents[1].name + "."))
                    self.assertTrue(session.get_bone_track("walk", "head", "rotate")["keyframes"])
                    self.assertEqual(session.write_preview()[0].suffix, ".json")
                finally:
                    session.close()
