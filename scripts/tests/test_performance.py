"""Gesture recording resampling, before/after curves, simplification and key protection."""
import copy
import unittest
from types import SimpleNamespace

from isolation import isolate

isolate()

from app.presentation import curves
from app.presentation.performance import Lane, resample
from app.ui.stores.recording import Take


class PerformanceTest(unittest.TestCase):
    def test_uniform_and_sparse_samples(self):
        samples = [(.25, {"x": 1., "y": 1.}), (.4, {"x": 4., "y": -2.}), (.501, {"x": 4., "y": 1.})]
        rows = resample(samples, 20.)
        self.assertEqual(len(rows), 7)
        self.assertAlmostEqual(rows[1][1]["x"], 2.)
        self.assertAlmostEqual(rows[2][1]["y"], -1.)
        self.assertEqual(rows[-1], samples[-1])
        with self.assertRaises(ValueError):
            resample([*samples, samples[-1]], 20.)
        track = SimpleNamespace(channels=("x", "y"), limits=None)
        lane = Lane(track, [], [dict(data, time=t) for t, data in rows], {"x": 0., "y": 0.}, spine=True)
        self.assertEqual(len(lane.keys(0, .001)), 3)
        self.assertEqual(len(lane.keys(0, 0)), 7)
        smooth = lane.keys(2, 0)
        self.assertGreater(smooth[3]["y"], -2.)
        self.assertEqual((smooth[0]["x"], smooth[-1]["y"]), (1., 1.))
        keys = lane.merge(smooth, 1, 20.)
        self.assertEqual((keys[0]["time"], keys[0]["x"]), (.2, 0.))
        self.assertEqual(keys[-1]["time"], .551)

    def test_rejoin_bezier_and_overlap(self):
        track = SimpleNamespace(channels=("value",), limits=(-1., 1.))
        frames = [{"time": 0., "value": .15, "interpolation": curves.BEZIER, "bezier": {"value": [.2, .05, .8, 1.]}},
                  {"time": .45, "value": .87}, {"time": 1., "value": .33}]
        before = copy.deepcopy(frames)
        lane = Lane(track, frames, [{"time": .3, "value": -.1}, {"time": .6, "value": .5}], {"value": 0.})
        self.assertEqual(lane.overlaps, 1)
        with self.assertRaises(ValueError):
            lane.merge(lane.keys(), 1., 30)
        result = lane.merge(lane.keys(), 1., 30, replace=True)
        self.assertEqual(frames, before)
        for t in (.02, .09, .25, .65, .94):
            self.assertAlmostEqual(curves.value_at(result, "value", t), curves.value_at(before, "value", t), places=7)
        self.assertEqual(curves.value_at(result, "value", .3), -.1)

    def test_rotation_unwinds_across_wrap(self):
        capture = Take(None, None, "a", 0, 0., 1., 30., False, "head", {"rotation": 175.}, [])
        capture.sample(0., {})
        capture.sample(.1, {"rotation": -179.})
        capture.sample(.2, {"rotation": -164.})
        capture.sample(.2, {"rotation": -50.})
        self.assertEqual([row["rotation"] for t, row in capture.raw], [175., 181., 196.])
