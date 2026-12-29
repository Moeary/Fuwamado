"""Fitting model parameters to dragged points, including the actual local Cubism Core."""
import math
import unittest

from isolation import ROOT, isolate

isolate()

from app.presentation import posing
from app.studio.live2d_editor_session import Live2DEditorSession
from app.studio.live2d_grab import Anchor
from app.studio.live2d_selection import SelectionScene


class PoseTest(unittest.TestCase):
    def test_bounds_multiple_parameters_and_singular_input(self):
        def measure(values, *, reference=False):
            u, v, w = (values.get(k, 0.) for k in "uvw")
            xy = u * 20 + w * 30, 14 * v - u * 2
            return (xy, [(30 * w, 0)]) if reference else xy

        limits = {k: (-1., 1.) for k in "uvw"}
        pose = dict.fromkeys(limits, 0.)
        local = posing.candidates(measure, limits, pose)
        self.assertEqual(local[0].name, "u")
        self.assertEqual(posing.candidates(measure, limits, pose, local=False)[0].name, "w")
        self.assertEqual(posing.fit(measure, local, (0, 0)), {})
        values = posing.fit(measure, local, (10, 5))
        self.assertLess(math.dist(measure(values), (10, 5)), .02)
        self.assertTrue(all(-1 <= v <= 1 for v in posing.fit(measure, local, (120, -100)).values()))
        focused = posing.candidates(measure, limits, pose, focus="v")
        self.assertEqual(posing.fit(measure, focused, (1400, -422)), {"v": -1.})
        self.assertFalse(posing.fit(measure, focused, (100, 0)))
        with self.assertRaises(ValueError):
            posing.fit(measure, local, (math.nan, 0))

    def test_native_mesh_anchor_and_core_restore(self):
        tested = []
        for model, y in (("Haru", .16), ("Hiyori", .19), ("Mao", .26), ("Wanko", .6)):
            path = ROOT / ".models" / "live2d" / model / f"{model}.model3.json"
            if not path.exists():
                continue
            with self.subTest(model=model):
                doc = Live2DEditorSession(path)
                self.addCleanup(doc.close)
                core = doc._core_model
                if core is None:
                    continue
                tested.append(model)
                base = doc.pose_at(None, 0)
                snap = doc.exact_pose_mesh(base)
                scene = SelectionScene(snap, doc.texture_paths)
                w, h = (snap["canvas"][k] for k in ("width", "height"))
                point = (w * .49, y * h)
                anchor = Anchor.pick(scene, point)
                self.assertLess(math.dist(anchor.position(snap), point), 1e-4)
                limits = {p["id"]: (p["min"], p["max"]) for p in doc.parameters}
                before = core.apply_parameters({})
                with anchor.probe(core, base) as measure:
                    self.assertLess(math.dist(measure({}), point), 1e-4)
                    candidates = posing.candidates(measure, limits, base)
                    changes = posing.fit(measure, candidates, (w * .01, 0.))
                    self.assertTrue(changes)
                    expected = measure(changes)
                    self.assertLess(math.dist(expected, (point[0] + w * .01, point[1])), w * .0001)
                self.assertEqual(core.apply_parameters({}), before)
                with self.assertRaises(ValueError), anchor.probe(core, base) as measure:
                    measure(changes)
                    measure({candidates[0].name: float("inf")})
                self.assertEqual(core.apply_parameters({}), before)
                result = doc.exact_pose_mesh({**base, **changes})
                self.assertLess(math.dist(expected, anchor.position(result)), 1e-4)
        if not tested:
            self.skipTest("requires Cubism Core and local models")
