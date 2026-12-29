"""Indexed native vertices, weighted inverse edits, interpolation and private preview semantics."""
import copy
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim

from app.core.animation_render import checked_frame
from app.core.spine_geometry import Attachment, Surface, active, skins
from app.presentation import spine_mesh
from app.spine import EditorSpine
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_session import SpineEditorSession


class MeshTest(unittest.TestCase):
    def setUp(self):
        # Mixed bone, skin link and timeline ownership in the 4.3 JSON layout.
        self.rig = {"bones": [{"name": "root"}, {"name": "head"}],
                    "slots": [{"name": "base", "bone": "root"}, {"name": "side", "bone": "head"}],
                    "skins": [{"name": "default", "attachments": {"base": {"mesh": {
                        "type": "mesh", "vertices": [2, 0, .1, 0, .25, 1, .2, 1, .75, 1, 1, 1, 0, 1, 1, 0, 0, 1, 1],
                        "uvs": [0, 0, 1, 0, 0, 1], "triangles": [0, 1, 2]}}}},
                              {"name": "alt", "attachments": {"side": {"link": {
                                  "type": "mesh", "source": "mesh", "slot": "base"}}}}]}

    def test_links_retain_weights_and_topology(self):
        target = active(skins(self.rig), ("default", "alt"), "side", "link")
        surface = Surface.read(self.rig, target)
        self.assertEqual(surface.source, Attachment("default", "base", "mesh"))
        self.assertEqual(surface.timeline, surface.source)
        self.assertEqual(surface.adjacent({0}), (0, 1, 2))
        self.assertEqual(surface.size, 8)
        poses = [[0, 0, 1, 0, 0, -1], [0, 0, .5, .5, -.5, 1.2]]
        shift = surface.move(poses, {0: (7, -9)}, setup=True)
        self.assertEqual(set(shift), {2, 3, 6, 7})
        self.assertAlmostEqual(.25 * shift[2] + .75 * (.5 * shift[6] + .5 * shift[7]), 7.)
        self.assertAlmostEqual(-.25 * shift[3] + .75 * (-.5 * shift[6] + 1.2 * shift[7]), -9.)
        target.data(skins(self.rig))["timelines"] = False
        self.assertEqual(Surface.read(self.rig, target).timeline, target)
        with self.assertRaises(AnimationEditingError):
            surface.move([[0] * 6] * 2, {0: (1., 0.)})
        surface.source.data(skins(self.rig)).update(source="link", skin="alt", slot="side")
        with self.assertRaises(AnimationEditingError):
            Surface.read(self.rig, target)

    def test_falloff(self):
        shifts = spine_mesh.displacement([(0, 0), (5, 0), (10, 0), (100, 0)], {0, 3}, 8, -8, 10)
        self.assertEqual(shifts, {0: (8, -8), 1: (4, -4), 3: (8, -8)})


class NativeMeshTest(unittest.IsolatedAsyncioTestCase):
    async def test_move_in_world_space_and_reopen(self):
        tested = []
        for family in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            model = ROOT / ".models/spine" / family / "spineboy/spineboy-pro.json"
            if not model.is_file() or not anim.available("spine", family=family):
                continue
            with self.subTest(family=family), tempfile.TemporaryDirectory() as out:
                tested.append(family)
                doc = SpineEditorSession.open(model)
                self.addCleanup(doc.close)
                actor = EditorSpine(doc.write_preview()[0], animation="walk", loop=False, width=230, height=320, pixel_ratio=1)
                async with actor.session() as session:
                    for slot in ("front-shin", "head"):
                        surface = Surface.read(doc.document, Attachment("default", slot, slot))
                        self.assertEqual(surface.weighted, slot == "head")
                        actor.mark_mesh(surface.overlay())
                        self.assertNotIn("mesh_edit", [c[0] for c in actor.clone()._changes()])
                        doc.write_preview()
                        frame = await checked_frame(session, 0, ("document", []), ("animation", "walk", False),
                                                    *actor._take_commands(), ("seek", .25))
                        before = frame.state["mesh"]["points"]
                        self.assertEqual(len(before), len(surface.vertices))
                        existing = spine_mesh.timeline(doc, "walk", surface.timeline)
                        moves = surface.move(frame.state["bones"], {0: (17., -12.)})
                        edit = spine_mesh.edit(doc, surface, "walk", .25, moves=moves)
                        initial = copy.deepcopy(doc.project._animation("walk"))
                        edit.preview(doc)
                        self.assertEqual(initial, doc.project._animation("walk"))
                        edit.commit(doc)
                        doc.write_preview()
                        changed = await checked_frame(session, 0, ("document", []), ("animation", "walk", False), ("seek", .25))
                        points = changed.state["mesh"]["points"]
                        self.assertAlmostEqual(points[0][0] - before[0][0], 17., delta=.01)
                        self.assertAlmostEqual(points[0][1] - before[0][1], -12., delta=.01)
                        if existing:
                            # The original 3.8 head already has animated deformation.
                            # The same interpolation in native floats vs doubles can
                            # differ by a few ulps. Compare ALL unaffected coordinates.
                            for a, b in zip(points[1:], before[1:], strict=True):
                                for x, y in zip(a, b, strict=True):
                                    self.assertAlmostEqual(x, y, delta=.0001)
                            self.assertEqual(len(spine_mesh.timeline(doc, "walk", surface.timeline)), len(existing) + 1)
                            continue
                        self.assertEqual(points[1:], before[1:])
                        spine_mesh.edit(doc, surface, "walk", .5, reset=[0]).commit(doc)
                        spine_mesh.edit(doc, surface, "walk", .25, interpolation="smooth").commit(doc)
                        spine_mesh.edit(doc, surface, "walk", .375).commit(doc)
                        keys = spine_mesh.timeline(doc, "walk", surface.timeline)
                        self.assertEqual(len(keys), 3)
                        for i, value in moves.items():
                            self.assertAlmostEqual(spine_mesh._dense(keys[1], surface.size)[i], value / 2, places=5)
                        spine_mesh.edit(doc, surface, "walk", .375, remove=True).commit(doc)
                        self.assertEqual(len(spine_mesh.timeline(doc, "walk", surface.timeline)), 2)
                        doc.undo()
                        self.assertEqual(len(spine_mesh.timeline(doc, "walk", surface.timeline)), 3)
                saved = doc.save_copy(Path(out) / "export")["model_path"]
                again = SpineEditorSession.open(saved)
                self.addCleanup(again.close)
                actor = EditorSpine(again.write_preview()[0], animation="walk", loop=False, width=230, height=320, pixel_ratio=1)
                async with actor.session() as session:
                    reopened = await checked_frame(session, 0, ("mesh_edit", surface.overlay()), ("seek", .25))
                    self.assertEqual(reopened.state["mesh"]["points"], points)
        if not tested:
            self.skipTest("needs a Spineboy sample and local runtime")
