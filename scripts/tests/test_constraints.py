"""IK, transform, path, physics and slider channels on old and recent runtimes."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from render_checks import assert_render

from app.presentation.spine_constraints import Binding, all_tracks
from app.spine import EditorSpine
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_session import SpineEditorSession


def fixture(version, kind, row, motion):
    setup = {"name": "c", **row}
    document = {"constraints": [dict(setup, type=kind)]} if version.startswith("4.3") else {kind: [setup]}
    animation = {kind: {"c": motion}}
    project = SimpleNamespace(version=version, _animation=lambda _: animation)
    return SimpleNamespace(document=document, project=project, _change=lambda edit: edit(), duration=lambda _: 2)


class ConstraintTest(unittest.IsolatedAsyncioTestCase):
    def test_transform_inheritance_and_per_channel_handles(self):
        for version in ("4.0", "4.1", "4.2", "4.3"):
            source = [{"mixX": .25, "mixScaleX": .5, "curve": [.3, .1, .6, .9] * 6}, {"time": 1}]
            doc = fixture(version, "transform", {"mixScaleX": .4, "mixX": -1}, source)
            ref, = all_tracks(doc.document)
            self.assertEqual(ref.setup_values(doc)["mixScaleY"], .4)
            ref.change_setup(doc, {"mixX": .8})
            self.assertEqual(ref.setup_values(doc)["mixY"], -1)
            frames = ref.frames(doc, "a")
            self.assertEqual(frames[0]["mixScaleY"], 1 if version == "4.3" else .5)
            self.assertEqual(frames[0]["mixY"], .25)
            target = {}
            ref.prepare(doc, "a", frames)(target)
            for actual, expected in zip(ref.raw(target)[0]["curve"], source[0]["curve"], strict=True):
                self.assertAlmostEqual(actual, expected)
            self.assertEqual(len(ref.preview(version, frames[0])), 6)
            ref.prepare(doc, "a", [])(target)
            self.assertEqual(target, {})

    def test_single_value_channels_setup_keys_and_flags(self):
        for version, kind, prop, key in (("3.8.99", "path", "position", "position"), ("4.1", "path", "spacing", "value"),
                                         ("4.3", "slider", "time", "value"), ("4.2", "physics", "mass", "value")):
            doc = fixture(version, kind, {prop: .5}, {prop: [{key: .22}, {key: .44, "time": 1}]})
            ref = Binding(kind, "c", prop)
            self.assertEqual(ref.setup_values(doc), {"value": .5})
            self.assertAlmostEqual(ref.values(doc, "a", .5)["value"], .33)
            result = {kind: {"c": {"unrelated": True}}}
            ref.prepare(doc, "a", ref.frames(doc, "a"))(result)
            self.assertAlmostEqual(ref.raw(result)[1][key], .44)
            self.assertEqual(result[kind]["c"]["unrelated"], True)
            if prop == "mass":
                self.assertEqual(ref.preview(version, {"value": 4}), {"mass_inverse": .25})
                with self.assertRaises(AnimationEditingError):
                    ref.change_setup(doc, {"value": 0})
        doc = fixture("3.8.99", "ik", {"mix": .5}, [{"time": .5, "stretch": True, "bendPositive": False}])
        ref, = all_tracks(doc.document)
        self.assertEqual(ref.values(doc, "a", .3)["mix"], .5)
        self.assertEqual(ref.preview("3.8.99", ref.values(doc, "a", .8))["bend"], -1)
        frames = [*ref.frames(doc, "a"), {"time": 1., "mix": .77, "softness": 2.}]
        out = {}
        ref.prepare(doc, "a", frames)(out)
        self.assertTrue(ref.raw(out)[1]["stretch"])
        self.assertFalse(ref.raw(out)[1]["bendPositive"])

    async def test_real_ik_preview_key_and_saved_pose(self):
        tested = []
        for family in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            model = ROOT / ".models" / "spine" / family / "spineboy/spineboy-pro.json"
            if not model.is_file() or not anim.available("spine", family=family):
                continue
            tested.append(family)
            with self.subTest(family=family), tempfile.TemporaryDirectory() as target:
                doc = SpineEditorSession.open(model)
                self.addCleanup(doc.close)
                ref = Binding("ik", "aim-ik")
                data = {"mix": 1., "softness": 0., "time": .25}
                source, _ = doc.write_preview()
                actor = EditorSpine(source, animation="walk", loop=False, width=140, height=164)
                async with actor.session() as session:
                    original = await session.frame(0, ("seek", .25))
                    changed = await session.frame(0, ("constraint", ref.name, ref.preview(family, data), ref.kind), ("seek", .25))
                    assert_render(self, changed.image(), original.image(), changed=True)
                    edit = ref.prepare(doc, "walk", [data])
                    doc.set_bone_tracks("walk", {}, additional=[edit])
                    doc.write_preview()
                    keyed = await session.frame(0, ("document", []), ("animation", "walk", False), ("seek", .25))
                    assert_render(self, keyed.image(), changed.image())
                saved = doc.save_copy(Path(target) / "copy")
                doc.undo()
                self.assertEqual(ref.frames(doc, "walk"), [])
                again = SpineEditorSession.open(saved["model_path"])
                self.addCleanup(again.close)
                self.assertEqual(ref.frames(again, "walk")[0]["mix"], 1.)
                actor = EditorSpine(again.write_preview()[0], animation="walk", loop=False, width=140, height=164)
                async with actor.session() as session:
                    frame = await session.frame(0, ("seek", .25))
                    assert_render(self, frame.image(), keyed.image())
        if not tested:
            self.skipTest("needs a local Spineboy sample")
