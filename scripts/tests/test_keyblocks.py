"""Time operations preserve interpolation and never damage the input on failure."""
from __future__ import annotations

import copy
import unittest

from isolation import isolate

isolate()

from app.presentation import curves, keyblocks


class KeyBlocksTest(unittest.TestCase):
    def make(self, *, shared=False):
        controls = [0.05, 0.75, 0.75, -1]
        return [{"time": .1, "x": 4, "y": -7, "interpolation": curves.BEZIER, "bezier_shared": shared,
                 "bezier": {"x": controls, "y": controls}, "bezier_value_scale": {"x": 2}},
                {"time": .4, "x": 4, "y": 7, "interpolation": curves.LINEAR},
                {"time": .7, "x": 5, "y": -10, "interpolation": curves.BEZIER,
                 "bezier": {"x": controls, "y": controls}},
                {"time": 1.5, "x": -5, "y": 4}]

    def change(self, frames, op, **kwargs):
        return keyblocks.transform(frames, (0, 1), op, channels=("x", "y"), fps=20, duration=2, **kwargs)

    def test_reverse_respects_handles_shared_and_equal_endpoints(self):
        for shared in (True, False):
            source = self.make(shared=shared)
            reverse = self.change(source, "reverse")
            for i in range(11, 70):
                for axis in ("x", "y"):
                    self.assertAlmostEqual(curves.value_at(source, axis, i / 100), curves.value_at(reverse, axis, 1 - i / 100), places=7)
            self.assertEqual(reverse[-1], source[-1])
            self.assertEqual(reverse[-2]["bezier"], source[-2]["bezier"])
            self.assertEqual(self.make(shared=shared), source)

    def test_reverse_rejects_an_unrepresentable_segment_before_mutating_any_key(self):
        frames = self.make()
        frames[1]["interpolation"] = curves.STEPPED
        before = copy.deepcopy(frames)
        with self.assertRaisesRegex(keyblocks.EditProblem, "step"):
            self.change(frames, "reverse")
        self.assertEqual(before, frames)
        self.assertEqual(self.change(frames, "reverse", inverse=True)[0]["interpolation"], curves.INVERSE_STEPPED)

    def test_split_shared_ease_with_a_flat_axis(self):
        frames = self.make(shared=True)
        at = .27
        keyed = {axis: curves.value_at(frames, axis, at) for axis in ("x", "y")}
        result, _ = curves.put(frames, at, keyed)
        self.assertEqual(result[1]["bezier"]["x"], result[1]["bezier"]["y"])
        for axis in keyed:
            for i in range(10, 41):
                self.assertAlmostEqual(curves.value_at(frames, axis, i / 100), curves.value_at(result, axis, i / 100), places=6)

    def test_clipboard_and_safe_merge(self):
        frames = self.make()
        block = keyblocks.capture("A", ("x", "y"), frames, (.1, .4))
        left = keyblocks.paste([], block, 0, 1)
        left[0]["bezier"]["x"][0] = .2
        self.assertEqual(block.frames[0]["bezier"]["x"][0], .05)
        self.assertEqual(frames, self.make())
        with self.assertRaisesRegex(keyblocks.EditProblem, "collision"):
            keyblocks.paste(frames, block, .1, 2)
        with self.assertRaisesRegex(keyblocks.EditProblem, "outside"):
            keyblocks.paste(frames, block, 1.8, 2)
        self.assertEqual(len(keyblocks.paste(frames, block, .1, 2, replace=True)), len(frames))
        with self.assertRaisesRegex(keyblocks.EditProblem, "collision"):
            keyblocks.paste(frames, block, .10005, 2, replace=True)

    def test_snap_and_stretch_are_atomic(self):
        frames = self.make()
        self.assertAlmostEqual(self.change(frames, "stretch", amount=2)[2]["time"], 1.4)
        self.assertAlmostEqual(self.change(frames, "shift", amount=2)[2]["time"], .8)
        self.assertEqual(self.change(frames, "delete"), frames[-1:])
        self.assertEqual(self.change(frames, "offset", amount=3)[1]["x"], 7)
        frames[1]["time"] = .101
        with self.assertRaisesRegex(keyblocks.EditProblem, "collision"):
            self.change(frames, "snap")
        self.assertEqual(frames[1]["time"], .101)


if __name__ == "__main__":
    unittest.main()
