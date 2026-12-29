"""Player clicks: rule isolation, ordered targets and portable action references."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from isolation import isolate

isolate()

from app.core.animation_render import SourceFileError
from app.core.reactions import ANY, Dispatcher, Profile, Rule, location, targets
from app.presentation.clicks import Draft
from app.ui.stores.viewer import react


def action(i):
    return SimpleNamespace(key=f"TapHead[{i}]", motion=("TapHead", i), index=i, label="TapHead")


ACTIONS = tuple(map(action, range(3)))
HEAD = "areas", "Head"
HIT = {"areas": ["Head", "Other"], "drawables": ["bangs"], "parts": ["hair"]}


class ReactionsTest(unittest.TestCase):
    def test_dispatch_and_debounce_are_per_window(self):
        profile = Profile((Rule(HEAD, ("TapHead[2]", "TapHead[1]"), cooldown=1.), Rule(ANY, mode="ignore")))
        left, right = Dispatcher(profile), Dispatcher(profile)
        self.assertEqual(left.choose(HIT, ACTIONS, now=0), 2)
        self.assertEqual(left.choose(HIT, ACTIONS, now=.8), -1)
        self.assertEqual(right.choose(HIT, ACTIONS, now=.8), 2)
        self.assertEqual(left.choose(HIT, ACTIONS, now=1), 1)
        self.assertEqual(left.choose(HIT, ACTIONS, now=2), 2)
        self.assertEqual(left.choose({"drawables": ["foot"]}, ACTIONS), -1)
        self.assertEqual(Dispatcher(Profile(automatic=False)).choose(HIT, ACTIONS), -1)
        self.assertIsNone(Dispatcher().choose(HIT, ACTIONS))
        self.assertEqual(Dispatcher().choose({}, ACTIONS), -1)
        profile = profile.remap({"TapHead[2]": "TapHead[1]"})
        player = Mock()
        self.assertTrue(react(player, ACTIONS, 0, HIT, Dispatcher(profile)))
        player.play_once.assert_called_once_with("TapHead", 1, then=("TapHead", 0))

    def test_rule_order_and_picker(self):
        hit = {"slot": "head", "bone": "b", "slots": ["head", "nose"], "boxes": ["face"]}
        expected = (("boxes", "face"), ("slots", "head"), ("slots", "nose"), ("bones", "b"), ANY)
        self.assertEqual(targets(hit), expected)
        draft = Draft(Profile(), ACTIONS, expected)
        draft.pick(targets(hit))
        draft.set(mode="ignore")
        draft.add()
        draft.set(target=ANY, mode="random")
        draft.toggle(ACTIONS[2].key)
        self.assertEqual(Dispatcher(draft.build()).choose(hit, ACTIONS), -1)
        draft.move(-1)
        self.assertEqual(Dispatcher(draft.build()).choose(hit, ACTIONS), 2)
        draft.set(target=expected[0])
        with self.assertRaises(ValueError):
            draft.build()
        draft.remove()
        self.assertEqual(draft.current.mode, "ignore")
        self.assertFalse(react(Mock(), ACTIONS, 1, hit, Dispatcher(draft.build())))

    def test_files_are_bounded_and_do_not_select_external_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = location(Path(tmp), "other/file", ACTIONS)
            path.parent.mkdir()
            self.assertNotEqual(path, location(Path(tmp), "other/file", ACTIONS[:-1]))
            profile = Profile((Rule(HEAD, (ACTIONS[2].key,)),), False)
            profile.save(path)
            self.assertEqual(profile, Profile.load(path))
            data = json.loads(path.read_text())
            for field, value in [("target", ["bad", "Head"]), ("cooldown", -1), ("cooldown", float("nan")),
                                 ("actions", [[]]), ("actions", [""]), ("actions", []), ("mode", {})]:
                row = {**data["rules"][0], field: value}
                path.write_text(json.dumps({**data, "rules": [row]}))
                with self.assertRaises(ValueError, msg=field):
                    Profile.load(path)
            draft = Draft(Profile(), ACTIONS, ())
            draft.set(actions=("../../external.motion3.json",))
            with self.assertRaises(ValueError):
                draft.build()
            path.write_text('{"Version":3}')
            with self.assertRaises(SourceFileError):
                profile.save(path)
            self.assertEqual(path.read_text(), '{"Version":3}')
