"""The Spine editor's view of a document, without a UI."""
import unittest

from isolation import isolate

isolate()

from app.presentation import curves, skeleton
from app.presentation.skeleton import BONE, SLOT, Row

DOCUMENT = {
    "bones": [{"name": "root"}, {"name": "arm", "parent": "root", "x": 5, "rotation": 90, "length": 10}, {"name": "hand", "parent": "arm"},
              {"name": "goal", "parent": "root"}],
    "slots": [{"name": "arm", "bone": "arm"}, {"name": "glove", "bone": "hand"}],
    "ik": [{"name": "reach", "bones": ["arm", "hand"], "target": "goal"}, {"name": "off", "bones": ["arm"], "target": "goal", "mix": 0}],
    "transform": [{"name": "follow", "bones": ["hand"], "target": "root"}],
    "skins": [{"name": "default", "attachments": {"arm": {"arm": {}}}},
              {"name": "red", "attachments": {"glove": {"glove": {"path": "red/glove"}, "old": {"name": "arm"}}}}],
}


class SkeletonTest(unittest.TestCase):
    def test_kinds(self):
        kinds = skeleton.bone_kinds(DOCUMENT)
        self.assertEqual(kinds, {"root": "fk", "arm": "ik", "hand": "ik", "goal": "target"})
        self.assertEqual(set(skeleton.shown_bones(kinds, skeleton.IK)), {"arm", "hand", "goal"})
        self.assertEqual(skeleton.ik_links(DOCUMENT), [("hand", "goal")])

    def test_tree(self):
        self.assertEqual(skeleton.tree(DOCUMENT), [
            Row(BONE, "root", 0, True), Row(BONE, "arm", 1, True), Row(SLOT, "arm", 2), Row(BONE, "hand", 2, True), Row(SLOT, "glove", 3),
            Row(BONE, "goal", 1)])
        self.assertEqual([r.name for r in skeleton.tree(DOCUMENT, closed=("arm",))], ["root", "arm", "goal"])
        self.assertEqual(skeleton.tree(DOCUMENT, search="GLO"), [Row(SLOT, "glove", 0)])
        self.assertEqual(skeleton.parents(DOCUMENT, "hand"), ["arm", "root"])
        self.assertEqual(skeleton.slots_below(DOCUMENT, "arm"), ["arm", "glove"])

    def test_regions(self):
        self.assertEqual(skeleton.region_users(DOCUMENT, "arm", "red"), [("arm", "arm"), ("glove", "old")])
        self.assertEqual(skeleton.region_users(DOCUMENT, "red/glove", "default"), [])

    def test_posed_bones(self):
        rows = [[0, 0, 1, 0, 0, 1, True], [5, 0, 0, -1, 1, 0, True], [5, 10, 0, -1, 1, 0, True], [0, 0, 1, 0, 0, 1, False]]
        bones = skeleton.posed_bones(DOCUMENT, rows, {"arm": {"rotation": 15.0, "x": 1.0}})
        self.assertEqual((bones[1].rotation, bones[1].x, bones[1].tip, bones[2].parent), (105.0, 6.0, (5, 10), 1))
        self.assertTrue(bones[3].is_ik_target and not bones[3].active)

    def test_one_curve_for_both_channels(self):
        before = [{"time": 0.0, "x": 0.0, "y": 0.0, "interpolation": "bezier", "bezier": {"x": [0.1, 0, 0.9, 1], "y": [0.1, 0, 0.9, 1]}},
                  {"time": 1.0, "x": 1.0, "y": 0.0}]
        after = curves.move_handle([{**before[0], "bezier_shared": True}, before[1]], 0, "x", 0, 0.5, 0.25)
        shared = skeleton.shared_curves(after, before)
        self.assertEqual(shared[0]["bezier"], {"x": [0.5, 0.25, 0.9, 1], "y": [0.5, 0.25, 0.9, 1]})
        # The channel whose value stays the same is drawn flat, whatever the curve.
        self.assertEqual(curves.value_at(shared, "y", 0.4), 0.0)
        self.assertGreater(curves.value_at(shared, "x", 0.9), 0.5)
        self.assertEqual(curves.move_handle(shared, 0, "y", 0, 0.2, 3.0)[0]["bezier"]["y"], [0.2, 0.25, 0.9, 1])


if __name__ == "__main__":
    unittest.main()
