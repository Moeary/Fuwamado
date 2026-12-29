"""Rigid slot artwork: inverse transforms, new variants, source isolation and SDK reload."""
import tempfile
import unittest
from pathlib import Path

from isolation import isolate

isolate()

import flet_anim as anim
from render_checks import assert_render
from test_sequences import numbered

from app.core.animation_render import checked_frame
from app.core.spine_geometry import Attachment, skins
from app.presentation.spine_region import Matrix, Placement
from app.spine import EditorSpine
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_session import SpineEditorSession

REF = Attachment("default", "lamp", "led")


class RegionTest(unittest.IsolatedAsyncioTestCase):
    def test_inverse_reflection_shear_and_center(self):
        m = Matrix(11., -30., -2., .6, .3, 1.1)
        p = Placement.read({"skins": {"default": {"lamp": {"led": {"width": 12, "height": 4}}}}}, REF)
        q = p.change(x=7, y=-3, rotation=90, scaleX=-2., scaleY=.6)
        self.assertTrue(q.contains((1., 10.)))
        self.assertFalse(q.contains((10., 1.)))
        a = q.local(m, m.world((11., -3.)))
        b = q.local(m, m.world((7., 5.)))
        self.assertEqual(q.gesture("move", a, b), q.change(x=3., y=5.))
        self.assertEqual(q.gesture("rotate", a, b), q.change(rotation=180))
        self.assertEqual(q.gesture("scale", a, b), q.change(scaleX=-4., scaleY=1.2))
        with self.assertRaises(AnimationEditingError):
            Matrix(1, 2, 0, 0, 0, 0).local((1, 1))
        for fields in ({"scaleY": float("nan")}, {"x": True}, {"height": 0}, {"opacity": .6}):
            with self.assertRaises(AnimationEditingError):
                q.change(**fields)

    def test_variant_rollback_and_setup_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = SpineEditorSession.open(numbered(Path(tmp) / "source", "4.2"))
            self.addCleanup(doc.close)
            p = Placement.read(doc.document, REF)
            for args in [dict(name="led"), dict(name="new", image="absent"), dict(name="new", seconds=2., animation="lights")]:
                with self.assertRaises(AnimationEditingError):
                    p.duplicate(doc, **args)
                self.assertEqual(doc.attachments("lamp"), ["led"])
            copy = p.duplicate(doc, "new")
            self.assertEqual(copy.data(skins(doc.document))["path"], "led02")
            self.assertEqual(doc.attachment_at("lamp", "", 0.), "new")
            self.assertTrue(doc.undo())
            self.assertFalse(doc.undo())

    async def test_switch_and_transform_all_versions(self):
        tested = []
        for family in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            if not anim.available("spine", family=family):
                continue
            with self.subTest(family=family), tempfile.TemporaryDirectory() as tmp:
                tested.append(family)
                root = Path(tmp)
                path = numbered(root / "source", family)
                original = path.read_bytes()
                doc = SpineEditorSession.open(path)
                self.addCleanup(doc.close)
                p = Placement.read(doc.document, REF)
                other = p.duplicate(doc, "alt", image="led03", original_size=True, animation="lights", seconds=.4)
                alt = Placement.read(doc.document, other)
                variant = alt.change(x=5., y=-4., scaleX=-.5, scaleY=.5, rotation=25.)
                self.assertEqual(Placement.read(variant.preview(doc), other), variant)
                self.assertEqual(Placement.read(doc.document, other), alt)
                variant.commit(doc)
                self.assertEqual(Placement.read(doc.document, REF), p)
                self.assertTrue(doc.undo())
                self.assertTrue(doc.redo())
                saved = doc.save_copy(root / "copy")["model_path"]
                self.assertEqual(path.read_bytes(), original)
                result = SpineEditorSession.open(saved)
                self.addCleanup(result.close)
                self.assertEqual(Placement.read(result.document, other), variant)
                player = EditorSpine(saved, animation="lights", loop=False, width=144, height=144, pixel_ratio=1)
                async with player.session() as renderer:
                    one = (await checked_frame(renderer, 0, ("seek", .25))).image()
                    two = (await checked_frame(renderer, 0, ("seek", .65))).image()
                    back = (await checked_frame(renderer, 0, ("seek", .25))).image()
                assert_render(self, one, back)
                self.assertGreater(one.getchannel("G").getextrema()[1], 220)
                self.assertGreater(two.getchannel("B").getextrema()[1], 220)
                self.assertLess(sum(two.getchannel("A").tobytes()), .5 * sum(one.getchannel("A").tobytes()))
        if not tested:
            self.skipTest("No Spine runtimes installed")
