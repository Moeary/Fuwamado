"""Portable masks, rig conversions and the transition interval."""
import json
import tempfile
import unittest
from pathlib import Path

from isolation import isolate

isolate()

from app.core.models import LIVE2D, SPINE
from app.core.pose_library import FORMAT, Book, Pose, location
from app.core.recipes import SourceFileError
from app.presentation import curves
from app.presentation.pose_apply import REST, channels, collisions, insert, mix


class PoseTest(unittest.TestCase):
    def test_interchange(self):
        book = Book(LIVE2D, (Pose("笑", (("Smile", (1.,)),)),))
        with tempfile.TemporaryDirectory() as folder:
            path = location(Path(folder), LIVE2D, "model")
            path.parent.mkdir()
            book.save(path)
            self.assertEqual(Book.load(path), book)
            both = book.merge(book)
            self.assertEqual([p.name for p in both.poses], ["笑", "笑 (2)"])
            with self.assertRaises(ValueError):
                book.merge(Book(SPINE))
            for rows in ([["A", [1]], ["A", [2]]], [["A", [None]]], ["aa"], [[]], [[[], []]], [["Z", [True]]]):
                path.write_text(json.dumps({"format": FORMAT, "version": 1, "kind": LIVE2D, "poses": [{"name": "A", "rows": rows}]}))
                with self.assertRaises(ValueError):
                    Book.load(path)
            path.write_text("{}")
            with self.assertRaises(SourceFileError):
                book.save(path)

    def test_subset_clamp_and_short_rotation(self):
        base = Pose("", (("Mouth", (0.,)),))
        goal = Pose("B", (("Mouth", (1.8,)), ("missing", (.5,))))
        self.assertEqual(mix(LIVE2D, base, goal, .25, limits={"Mouth": (0, 1)}).rows, (("Mouth", (.25,)),))
        self.assertEqual(goal.subset({"Mouth"}).rows, (("Mouth", (1.8,)),))
        a = Pose("", (("k", (175., *REST[1:])),))
        b = Pose("", (("k", (-165., *REST[1:])),))
        self.assertEqual(mix(SPINE, a, b, .5).rows[0][1][0], 185)
        target = (10, 3, 2, 1, 1, 0, 0)
        paths = dict(channels({"translatex": []}, REST, target))
        self.assertEqual(set(paths), {"translatex", "translatey", "rotate"})
        self.assertEqual(paths["translatex"], ({"value": 0.}, {"value": 3.}))
        with self.assertRaises(ValueError):
            list(channels({"translate": [], "translatey": []}, REST, target))

    def test_replacement_keeps_neighbors(self):
        original = [{"time": 0., "v": 0., "interpolation": "bezier", "bezier": {"v": curves.EASE}},
                    {"time": 1., "v": 2.}, {"time": 2., "v": .8}, {"time": 3., "v": 0.}]
        a, b = {"v": 2.}, {"v": 1.}
        self.assertEqual(collisions(original, 1., 2., a), 1)
        result = insert(original, 1., 2., a, b, "smooth")
        self.assertEqual(result[0], original[0])
        self.assertEqual(result[-1], original[-1])
        for t, expected in ((1., 2.), (1.25, 1.84375), (1.5, 1.5), (1.75, 1.15625), (2., 1.)):
            self.assertAlmostEqual(curves.value_at(result, "v", t), expected)
        self.assertEqual(original[2]["v"], .8)
        self.assertEqual(insert(original, 1., 3., a, b, "stepped")[1]["interpolation"], "stepped")
