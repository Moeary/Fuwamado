"""Indexed curve evaluation must match the editor's reference evaluator even at discontinuities."""
from __future__ import annotations

import json
import random
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

from studio.test_live2d_editor_session import make_model

from app.studio.live2d_editor_session import Live2DEditorSession
from app.studio.model.motions import IndexedCurve, _evaluate_segments


class IndexTest(unittest.TestCase):
    def test_restricted_and_unrestricted_curves(self):
        raw = [0., 0.]
        for start in range(25):
            kind = start % 4
            raw.append(kind)
            if kind == 1:
                raw.extend([start + .1, 2., start + .6, -5.])
            raw.extend([start + 1., (start - 1) * .1])
        for restricted in (False, True):
            index = IndexedCurve(raw, restricted)
            for edge in range(30):
                for delta in (-.25, -1.001e-9, -1e-9, -1e-10, 0., 1e-9, .12, .8):
                    t = edge + delta
                    self.assertEqual(index.at(t), _evaluate_segments(raw, t, restricted=restricted))

    def test_index_invalidation(self):
        with tempfile.TemporaryDirectory() as folder:
            model = make_model(Path(folder))
            doc = Live2DEditorSession(model)
            try:
                name = "Test"
                doc.project.create_animation(name, duration=1.)
                key = doc.parameters[0]["id"]
                original = doc.pose_at(name, .1)
                initial = doc.motion_index(name)
                doc.set_keyframes(name, key, [{"time": 0., "value": doc.parameters[0]["max"]}])
                self.assertIsNot(doc.motion_index(name), initial)
                after = doc.pose_at(name, .1)
                self.assertEqual(after[key], doc.parameters[0]["max"])
                doc.undo()
                self.assertEqual(doc.pose_at(name, .1), original)
                doc.redo()
                self.assertEqual(doc.pose_at(name, .1), after)
            finally:
                doc.close()

    def test_sample_library(self):
        n = 0
        rand = random.Random(93)
        for file in (ROOT / ".models/live2d").glob("**/*.motion3.json"):
            motion = json.loads(file.read_text(encoding="utf-8-sig"))
            restricted = motion["Meta"].get("AreBeziersRestricted", False)
            seconds = [0., motion["Meta"]["Duration"], *(rand.random() * motion["Meta"]["Duration"] for _ in range(4))]
            for curve in motion["Curves"]:
                index = IndexedCurve(curve["Segments"], restricted)
                for t in seconds:
                    self.assertEqual(index.at(t), _evaluate_segments(curve["Segments"], t, restricted=restricted))
                    n += 1
        if not n:
            self.skipTest("needs installed Live2D motion samples")
