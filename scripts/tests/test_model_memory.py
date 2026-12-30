"""Model defaults survive catalog changes. Desktop projection uses logical window coordinates."""
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from isolation import isolate

isolate()

from app.core.spine_mix import Overlay
from app.presentation.desktop_map import Box, Map, workspace
from app.presentation.playback import next_action, resolve_playlist
from app.presentation.playback_memory import capture, restore
from app.ui.services.desktop import displays


def actions(keys):
    return tuple(SimpleNamespace(key=k, index=i, motion=k, duration=2.) for i, k in enumerate(keys))


class Playback(unittest.TestCase):
    def test_queue_ignores_removed_actions_and_skips_static_poses_only_for_autoplay(self):
        catalog = actions(["idle", "pose", "wave"])
        catalog[1].duration = 0
        order = resolve_playlist(["gone", "wave", "pose", "idle", None, "idle"], catalog)
        self.assertEqual(order, (2, 1, 0))
        self.assertEqual(next_action(catalog, order, 2, "sequence"), 1)
        self.assertEqual(next_action(catalog, order, 2, "sequence", automatic=True), 0)
        self.assertEqual(next_action(catalog, order, 0, "shuffle", automatic=True), 2)
        self.assertIsNone(next_action(catalog, (1,), 1, "sequence", automatic=True))
        self.assertEqual(next_action(catalog, (), None, "sequence", -1), 2)

    def test_reorder_and_stale_items(self):
        state = SimpleNamespace(kind="spine", actions=actions(["idle", "wave", "jump"]), action=1, mirrored=True,
                                speed=.5, play_mode="sequence", playlist=(0, 2, 1), play_range=(.3, 1.4),
                                mixer=(Overlay("jump"), Overlay("idle")))
        data = capture(state, ("base", "left", "cap"))
        options = restore(data, "spine", actions(["wave", "idle"]), ["base", "cap"])
        self.assertEqual((options.action, options.playlist, options.look), (0, (1, 0), ("base", "cap")))
        self.assertEqual((options.mirrored, options.speed, options.span), (True, .5, (.3, 1.4)))
        self.assertEqual(options.mixer, (Overlay("idle"),))
        self.assertIsNone(restore(data, "live2d", (), ()))
        gone = restore(data, "spine", actions(["other"]), ())
        self.assertEqual((gone.action, gone.span, gone.playlist), (None, None, ()))

    def test_invalid_data_cannot_select_a_motion_by_index(self):
        data = dict(kind="spine", action=1, speed=float("inf"), mirrored=1, look=[], mode=[], playlist=[{}, None, 1],
                    span=(0, 2), mixer=["unknown"])
        clean = restore(data, "spine", actions(["0", "1"]), ())
        self.assertEqual((clean.action, clean.mode, clean.playlist, clean.speed, clean.mirrored), (None, "repeat", (), 1., False))
        self.assertIsNone(restore("oops", "spine", (), ()))


class Position(unittest.TestCase):
    def test_two_displays_and_local_drag_preserve_the_grab_offset(self):
        left, right = Box(-1440, -60, 1440, 900), Box(0, 24, 1728, 1056)
        screens, real = workspace([], [left, right, Box(0, 0, 1728, 1117), right])
        self.assertEqual(len(screens), 2)
        self.assertTrue(real)
        transform = Map.within(screens, 467, 240)
        pet = Box(-900, 120, 190, 380)
        rect = transform.rect(pet)
        x, y = transform.at(rect["left"] + 16 * transform.scale, rect["top"] + 20 * transform.scale)
        self.assertEqual(transform.place(pet, x, y, (16, 20)), pet)
        self.assertEqual(transform.place(pet, 700, 810, (16, 20)), Box(684, 700, 190, 380))
        self.assertEqual(transform.place(pet, -1600, -250), Box(-1440, -60, 190, 380))
        self.assertEqual(transform.place(pet, 500, 500).center, (500, 500))

    def test_oversized_window_and_no_reported_monitor(self):
        area = Box(100, 0, 320, 240)
        self.assertEqual(area.fit(400, 300, 0, 0), Box(60, -30, 400, 300))
        screens, real = workspace([Box(-800, -20, 100, 350), area], (None, None))
        self.assertFalse(real)
        self.assertEqual(screens, (Box(-800, -20, 1220, 350),))
        self.assertGreater(Map.within(workspace([], ())[0], 0, 0).scale, 0)

    def test_windows_uses_each_work_area_and_tolerates_an_unplug(self):
        areas = {"a": (-1440, -60, 0, 800), "b": (0, 0, 1920, 1040)}
        api = SimpleNamespace(error=OSError, EnumDisplayMonitors=lambda: [(k, None, None) for k in areas],
                              GetMonitorInfo=lambda key: {"Work": areas[key]})
        with patch.object(sys, "platform", "win32"), patch.dict(sys.modules, win32api=api):
            self.assertEqual(displays(), (Box(-1440, -60, 1440, 860), Box(0, 0, 1920, 1040)))
            api.GetMonitorInfo = lambda key: {}
            self.assertEqual(displays(), ())

    def test_removing_the_monitor_does_not_strand_a_window(self):
        secondary, main = Box(-1280, -80, 1280, 960), Box(0, 0, 1920, 1080)
        pet = Box(-660, 150, 240, 300)
        self.assertTrue(pet.reachable([main, secondary]))
        self.assertFalse(pet.reachable([main]))
        self.assertTrue(pet.reachable([]))
        self.assertTrue(Box(-120, 150, 240, 300).reachable([main]))
