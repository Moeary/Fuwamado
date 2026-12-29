"""Region grids and normalized painting over real sparse deform keys."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from isolation import isolate

isolate()

import flet_anim as anim
from PIL import Image, ImageChops, ImageDraw, ImageStat
from render_checks import assert_render

from app.core.spine_create import VERSIONS, Board, Settings
from app.core.spine_geometry import Attachment, Surface
from app.presentation import spine_mesh
from app.presentation.mesh_grid import Grid, _layout
from app.presentation.spine_weights import Brush, set_value
from app.spine import EditorSpine
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_session import SpineEditorSession


class WeightsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.paths = [self.folder / (name + ".png") for name in ("part", "tip")]
        for i, file in enumerate(self.paths):
            image = Image.new("RGBA", (128, 88))
            ImageDraw.Draw(image).ellipse((20, 10, 103, 82) if not i else (1, 60, 18, 77), fill="green" if i else "red")
            image.save(file)
        self.board = Board.read(self.paths)

    def open(self, version):
        path = Settings(version).plan(self.board).save(self.folder / version, "mesh")
        doc = SpineEditorSession.open(path)
        self.addCleanup(doc.close)
        doc.set_bone_transform("tip", dict(rotation=58, scaleY=-.82, shearY=17., scaleX=1.3))
        return doc

    def test_probability_and_grid(self):
        self.assertEqual(set_value({0: .5, 1: .5}, 2, .5, 0), {0: .25, 1: .25, 2: .5})
        self.assertEqual(set_value({2: 1.}, 2, .5, 0), {0: .5, 2: .5})
        self.assertEqual(set_value({0: 1.}, 0, 0., 0), {0: 1.})
        hull, points, triangles = _layout(5, 4)
        self.assertEqual((hull, len(points), len(triangles)), (18, 30, 120))
        self.assertEqual(set(triangles), set(range(30)))
        self.assertTrue(all(x in (0, 5) or y in (0, 4) for x, y in points[:hull]))

    def test_stroke_density_selection_history_and_pruning(self):
        doc = self.open("4.2.11")
        ref = Attachment("default", "part", "part")
        Grid.make(doc, ref, 2, 2).commit(doc)
        surface = Surface.read(doc.document, ref)
        brush = Brush(doc, surface, [[0, 0, 1, 0, 0, 1, True]] * 3)
        points = [(100 * u, 100 * v) for u, v in brush.uvs]
        brush.stroke(points, (0, 0), 11, start=True)
        brush.stroke(points, (100, 0), 11)
        self.assertTrue(brush.finish(2, "add", .5))
        self.assertEqual(brush.weights(2), [.5] * 3 + [0.] * 6)
        brush.stroke(points, (0, 0), 100, [0, 1], start=True)
        self.assertTrue(brush.finish(2, "erase", .2))
        self.assertEqual(brush.weights(2)[2], .5)
        self.assertAlmostEqual(brush.weights(2)[0], .3)
        brush.undo()
        brush.undo()
        self.assertFalse(brush.changed)
        brush.undo(True)
        brush.edit({8: 1.}, 2, "smooth", 1.)
        self.assertGreater(brush.row(8)[2], 0.)
        for row in brush.changed.values():
            self.assertAlmostEqual(sum(row.values()), 1.)
        before = doc._signature()
        draft = brush.proposal()
        draft.preview(doc)
        self.assertEqual(before, doc._signature())
        draft.commit(doc)
        self.assertTrue(Surface.read(doc.document, ref).weighted)
        with self.assertRaises(AnimationEditingError):
            draft.commit(doc)
        doc.undo()
        self.assertEqual(doc._signature(), before)

    async def test_runtime_offsets_survive_weight_count_changes(self):
        tested = []
        for version in VERSIONS:
            if not anim.available("spine", family=version[:3]):
                continue
            tested.append(version)
            with self.subTest(version=version):
                doc = self.open(version)
                ref = Attachment("default", "part", "part")
                source = doc.write_preview()[0]
                actor = EditorSpine(source, animation="idle", loop=False, width=366, height=256, pixel_ratio=1)
                async with actor.session() as player:
                    before = (await player.frame(0, ("seek", 0.))).image()
                    grid = Grid.make(doc, ref, 5, 3)
                    grid.commit(doc)
                    doc.write_preview()
                    reload = (("document", []), ("animation", "idle", False))
                    posed = await player.frame(0, *reload, ("seek", 0.))
                    self.assertLess(max(ImageStat.Stat(ImageChops.difference(before, posed.image())).mean), .05)
                    surface = Surface.read(doc.document, ref)
                    for t, d in ((.1, 1.), (.7, -1.)):
                        spine_mesh.edit(doc, surface, "idle", t, moves={0: d * 2, 1: d * 5, 7: d, 13: d * 6, 41: d}).commit(doc)
                    doc.write_preview()
                    marks = (.1, .37, .7)
                    original = [(await player.frame(0, *reload, ("seek", t))).image() for t in marks]
                    assert_render(self, original[0], original[-1], changed=True)
                    for j, weight in enumerate((.6, .95, 0.)):
                        brush = Brush(doc, Surface.read(doc.document, ref), posed.state["bones"])
                        brush.edit(dict.fromkeys([0, 6, 7, 20, 22], 1.), 2, "set", weight)
                        brush.proposal().commit(doc)
                        doc.write_preview()
                        for t, image in zip(marks, original, strict=True):
                            rebound = (await player.frame(0, *reload, ("seek", t))).image()
                            self.assertLess(max(ImageStat.Stat(ImageChops.difference(image, rebound)).mean), .04, (version, j, t))
                saved = doc.save_copy(self.folder / (version + "-out"))
                again = SpineEditorSession.open(saved["model_path"])
                try:
                    self.assertEqual(Surface.read(again.document, ref).size, surface.size)
                    self.assertEqual(again.document["animations"], doc.document["animations"])
                finally:
                    again.close()
        if not tested:
            self.skipTest("requires a Spine runtime")
