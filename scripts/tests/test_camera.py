"""Camera sampling, exact sub-takes, metadata validation and runtime parity."""
import unittest

from isolation import ROOT, isolate

isolate()

import flet_anim as anim

from app.core.animation_render import ExportOptions, checked_frame, export
from app.core.loading import load_model
from app.live2d import EditorLive2D
from app.spine import EditorSpine
from app.studio.animation_editing import AnimationEditingError
from app.studio.camera import EASES, Key, Track


class CameraRuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_sampled_view_matches_manual_framing_and_export(self):
        shot = Track((Key(0., .82, 0., -.12), Key(.40, 1.63, .25, -.4)))
        tested = []
        spine = ROOT / ".models/spine/4.2/spineboy/spineboy-pro.json"
        live = ROOT / ".models/live2d/Haru/Haru.model3.json"
        size = {"width": 156, "height": 214, "pixel_ratio": 1, "loop": False}
        for name, model in (("walk", spine), ("Idle[0]", live)):
            if not model.is_file():
                continue
            if model == spine:
                if not anim.available("spine", family="4.2"):
                    continue
                actor = EditorSpine(model, atlas=list(load_model(model).atlas), animation="walk", **size)
            else:
                if not anim.available("live2d"):
                    continue
                actor = EditorLive2D(model, motion=("Idle", 0), auto_blink=False, auto_breath=False, physics=False, **size)
            tested.append(name)
            with self.subTest(motion=name):
                actor.set_view(.9, -.1, .05)
                actor.set_cameras({name: shot})
                clone = actor.clone()
                self.assertTrue(any(c[0] == "camera_tracks" for c in clone._changes()))
                async with actor.session() as session:
                    await checked_frame(session, 0)
                    await checked_frame(session, 0, *actor._take_commands())
                    active = await checked_frame(session, 0, ("seek", .25))
                    self.assertEqual(tuple(active.state["camera_view"]), shot.at(.25))
                    later = await checked_frame(session, .1)
                    for actual, expected in zip(later.state["camera_view"], shot.at(.35), strict=True):
                        self.assertAlmostEqual(actual, expected)
                    off = await checked_frame(session, 0, ("camera_tracks", {}), ("seek", .25))
                    self.assertNotIn("camera_view", off.state)
                    self.assertNotEqual(off.image().tobytes(), active.image().tobytes())
                    await checked_frame(session, 0, ("camera_tracks", {name: shot.data()}), ("play_window", [.1, .3], True))
                    wrapped = await checked_frame(session, .15)
                    for actual, expected in zip(wrapped.state["camera_view"], shot.at(.2), strict=True):
                        self.assertAlmostEqual(actual, expected)
                # Compare the same motion history. Cubism keeps a single-precision SDK
                # clock across seeks, so two later seeks may differ at subpixel edges.
                async with actor.session() as session:
                    await checked_frame(session, 0)
                    await checked_frame(session, 0, ("view", *shot.at(.25)))
                    manually = await checked_frame(session, 0, ("seek", .25))
                    self.assertEqual(manually.image().tobytes(), active.image().tobytes())
                options = ExportOptions("pose", 156, 214, start=.25)
                for enabled in (False, True):
                    data = await export(clone, None, options, keep_view=enabled)
                    if enabled:
                        self.assertEqual(data.tobytes(), active.image().tobytes())
                    else:
                        self.assertNotEqual(data.tobytes(), active.image().tobytes())
        if not tested:
            self.skipTest("needs a local Spine or Cubism model and matching runtime")


class CameraTest(unittest.TestCase):
    def test_key_editing(self):
        a = Key(.25, 1., .23, -.12)
        b = Key(.55, 2., .33, .6)
        track = Track().change(.25, a).change(.55, b)
        self.assertEqual(track.at(.1), a.view)
        self.assertEqual(track.at(1.), b.view)
        self.assertEqual(track.at(.4)[0], 1.5)
        self.assertEqual(track.key(.2499999), a)
        self.assertEqual(track.change(.25, None).keys, (b,))
        self.assertEqual(track.change(.25, Key(.251, 1.)).keys[0].time, .251)
        with self.assertRaises(AnimationEditingError):
            track.change(.25, b)

    def test_split_preserves_cubic_progress(self):
        for ease in (*EASES, "hold", (.123, .42)):
            track = Track((Key(.35, .12, 20, -7, ease), Key(.88, 2., -20, 8, ease), Key(1., 4.)))
            for start, end in ((0., .2), (0., 1.3), (.4, .51), (.58, 1.), (.35, .88), (.50, .992), (1., 2.)):
                scene = Track.read(track.cut(start, end).data(), end - start)
                for i in range(101):
                    t = min(end - start, (end - start) * i / 100)
                    for a, b in zip(scene.at(t), track.at(start + t), strict=True):
                        self.assertAlmostEqual(a, b, places=9, msg=(ease, start, end, t))

    def test_bad_camera(self):
        for value in ((0., True), (.1, 21), (-1., 1.), (2., 1.), (0., 1., float("nan")),
                      (0., 1., 1., -21), (0., 1., 0., 0., "bezier"), (0., 1., 0., 0., (1., 0.))):
            with self.assertRaises(AnimationEditingError):
                Track.read(Track((Key(*value),)).data(), 1.)
        with self.assertRaises(AnimationEditingError):
            Track((Key(.5, 1.), Key(.5, 1.))).checked(1.)
