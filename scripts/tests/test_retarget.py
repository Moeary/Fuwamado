"""Motion remapping across unrelated names, version families and engine files."""
import json
import tempfile
import unittest
from pathlib import Path

from isolation import isolate

isolate()

from studio.test_live2d_editor_session import make_model
from test_sequences import numbered

from app.core.models import LIVE2D, SPINE
from app.core.motion_edit import Timing
from app.core.motion_files import Clip, attach, payload, read
from app.presentation import retarget
from app.presentation.retarget import Address, Link, Rig
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_session import SpineEditorSession
from app.studio.live2d_editor_session import Live2DEditorSession

PARAM = Address("ParamAngleY", "Parameter")
SPIN = Address("root", "rotation")
LIGHT = Address("root", "scaleY")


def motion():
    return Clip("test", LIVE2D, {
        "Version": 3, "Meta": {"Duration": 2., "Fps": 30, "Loop": True},
        "Curves": [{"Target": "Parameter", "Id": "ParamAngleY", "Segments": [0., -8., 1, .21, 6., .8, 2., 1., 15., 2, 2., 30.]},
                   {"Target": "Model", "Id": "EyeBlink", "Segments": [0., .5, 0, .5, 1., 0, 1.5, 0.]},
                   {"Target": "PartOpacity", "Id": "Tail", "Segments": [0., .6, 3, 1., .9]}],
        "UserData": [{"Value": "event", "Time": .5}]}, Timing(2., 30, True), {})


class MappingTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name)
        self.signals = retarget.source(motion())
        self.rig = Rig(SPINE, "4.3.02", {SPIN: None, LIGHT: None})

    def test_match_and_limits(self):
        known = Address("PARAM_ANGLE_Y", "Parameter")
        rig = Rig(LIVE2D, "", {known: (-12., 40.)})
        self.assertEqual(retarget.matching(self.signals, rig), {})
        self.assertEqual(retarget.matching(self.signals, rig, normalize=True), {PARAM: Link(known)})
        link = Link(known, -1.).fit([1., 3., 2.], (-12., 40.))
        self.assertEqual((link.map(1., (-12., 40.)), link.map(3., (-12., 40.))), (40., -12.))
        self.assertEqual(link.map(6., (-12., 40.)), -12.)
        self.assertEqual(self.signals[Address("Tail", "PartOpacity")].at(.5), .9)
        self.assertEqual(self.signals[PARAM].at(1.99), 15.)
        self.assertEqual(self.signals[PARAM].at(2.), 30.)
        self.assertEqual(retarget.times(.28, 10), (0., .1, .2, .28))
        for d, f in ((0., 3), (1., 250.), (120., 120.), (1., float("nan"))):
            with self.assertRaises(ValueError):
                retarget.times(d, f)

    def test_map_reuse_and_rejection(self):
        path = self.path / "m.remap.json"
        links = {PARAM: Link(SPIN, -.4, .1), Address("Tail", "PartOpacity"): Link(LIGHT)}
        retarget.save(path, links)
        self.assertEqual(retarget.load(path, self.signals, self.rig), (links, 0))
        self.assertEqual(retarget.load(path, [PARAM], self.rig), ({PARAM: links[PARAM]}, 1))
        data = json.loads(path.read_text())
        data["links"][1]["to"] = data["links"][0]["to"]
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            retarget.load(path, self.signals, self.rig)
        for bad in ({PARAM: Link(SPIN, float("nan"))}, {src: Link(SPIN) for src in links}, {PARAM: Link(PARAM)}):
            with self.assertRaises(AnimationEditingError):
                retarget.transfer(motion(), self.signals, self.rig, bad, 30)

    def test_transfer_through_each_spine_family_back_to_cubism(self):
        folder = self.path / "cubism"
        folder.mkdir()
        live = Live2DEditorSession(make_model(folder))
        self.addCleanup(live.close)
        for family in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            with self.subTest(family=family):
                skeleton = SpineEditorSession.open(numbered(self.path / family, family))
                self.addCleanup(skeleton.close)
                links = {PARAM: Link(SPIN, -.5, 4.), Address("EyeBlink", "Model"): Link(LIGHT)}
                baked = retarget.transfer(motion(), self.signals, Rig.read(skeleton), links, 24)
                self.assertEqual(baked.family, family)
                self.assertEqual(set(baked.motion), {"bones"})
                self.assertEqual(baked.settings, Timing(2., 24., True))
                attach(skeleton, ((baked, "test"),))
                dest = skeleton.save_copy(self.path / ("out_" + family))["model_path"]
                new = SpineEditorSession.open(dest)
                self.addCleanup(new.close)
                path = self.path / "export.json"
                path.write_text(json.dumps(payload(new, "test")))
                again, = read(path)
                source = retarget.source(again)
                self.assertEqual(source[Address("root", "scaleX")].at(.75), 1.)
                for t in retarget.times(2., 24):
                    self.assertAlmostEqual(source[SPIN].at(t), -.5 * self.signals[PARAM].at(t) + 4., places=5)
                back = retarget.transfer(again, source, Rig.read(live), {SPIN: Link(PARAM, -2., 8.)}, 24)
                label = "Copy" + family.replace(".", "")
                attach(live, ((back, label),))
                for t in retarget.times(2., 24):
                    self.assertAlmostEqual(live.pose_at(label, t)["ParamAngleY"], self.signals[PARAM].at(t), places=5)
        result = Live2DEditorSession(live.save_copy(self.path / "roundtrip")["model_path"])
        self.addCleanup(result.close)
        for label in ("Copy38", "Copy40", "Copy41", "Copy42", "Copy43"):
            key = next(k for k, (group, slot) in result.project.bindings.items() if group == label and slot == 0)
            self.assertAlmostEqual(result.pose_at(key, 1.5)["ParamAngleY"], 15., places=5)
