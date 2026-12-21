import json
import tempfile
import unittest
from pathlib import Path

from app.studio.animation_editing import _motion_meta
from app.studio.live2d_pose import pose_groups, posed_parts


def curve(identifier, *segments):
    return {"Target": "PartOpacity", "Id": identifier, "Segments": list(segments)}


class PoseTests(unittest.TestCase):
    GROUPS = [[("A", []), ("B", ["B2"])], [("C", [])]]

    def test_the_curves_choose_one_part_of_a_group(self):
        self.assertEqual(posed_parts(self.GROUPS, None, 0), {"A": 1, "B": 0, "B2": 0, "C": 1})
        motion = {"Curves": [curve("A", 0, 1, 2, 1, 0, 2, 0, 0), curve("B", 0, 0, 2, 1, 1, 2, 2, 1)]}
        self.assertEqual(posed_parts(self.GROUPS, motion, 0.5)["A"], 1)
        self.assertEqual(posed_parts(self.GROUPS, motion, 1.5), {"A": 0, "B": 1, "B2": 1, "C": 1})

    def test_reading(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            document = {"FileReferences": {"Pose": "p.json"}}
            self.assertEqual(pose_groups(root, {"FileReferences": {}}), [])
            (root / "p.json").write_text("{", encoding="utf-8")
            self.assertEqual(pose_groups(root, document), [])
            (root / "p.json").write_text(json.dumps({"Groups": [[{"Id": "A", "Link": []}, {"Id": "B", "Link": ["B2"]}]]}), encoding="utf-8")
            self.assertEqual(pose_groups(root, document), [[("A", []), ("B", ["B2"])]])

    def test_a_duration_rounded_to_two_decimals_reaches_the_last_key(self):
        def motion(last):
            return {"Version": 3, "Meta": {"Duration": 4.43, "Fps": 30}, "Curves": [
                {"Target": "Parameter", "Id": "P", "Segments": [0, 0, 0, last, 1]}]}

        data = motion(4.433)
        _motion_meta(data)
        self.assertEqual(data["Meta"]["Duration"], 4.433)
        with self.assertRaises(ValueError):
            _motion_meta(motion(4.5))


if __name__ == "__main__":
    unittest.main()
