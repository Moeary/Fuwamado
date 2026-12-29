"""Clocked overlays render the same when playing, scrubbing and exporting."""
import os
import unittest

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
import numpy as np
from render_checks import assert_render

from app.core import animation_render, spine_mix
from app.core.spine_mix import Overlay
from app.spine import EditorSpine

SAMPLES = ROOT / ".models/spine"


class MixTest(unittest.IsolatedAsyncioTestCase):
    def test_rules(self):
        self.assertAlmostEqual(Overlay("walk", speed=.5, offset=.2).at(2, 1), .2)
        self.assertEqual(Overlay("walk", loop=False).at(3, 1), 1)
        data = spine_mix.data((Overlay("walk", reverse=True), Overlay("other")))
        self.assertEqual(spine_mix.restore(data, ["walk"], "3.8"), (Overlay("walk"),))
        for invalid in ({}, {"name": "walk", "speed": -1}, {"name": "walk", "offset": float("inf")},
                        {"name": "walk", "loop": 1}, {"name": []}, {"name": "walk", "weird": 5}):
            self.assertEqual(spine_mix.restore([invalid], ["walk"], "4.2"), ())
        with self.assertRaises(ValueError):
            spine_mix.data((Overlay("walk"),) * 32)

    def close_pixels(self, a, b):
        delta = np.abs(np.asarray(a).astype(float) - np.asarray(b))
        self.assertLess(delta.mean(), .03)
        self.assertLess((delta > 8).mean(), .0003)

    async def test_mixed_frames(self):
        tested = []
        for family in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            model = SAMPLES / family / "spineboy/spineboy-pro.json"
            if not model.is_file() or not anim.available("spine", family=family):
                continue
            tested.append(family)
            with self.subTest(family=family):
                actor = EditorSpine(model, atlas=model.parent / "spineboy.atlas", animation="idle", loop=False,
                                    width=172, height=200, pixel_ratio=1)
                actor.set_physics(False)
                layers = (Overlay("walk", alpha=.7, speed=.5, offset=.07, reverse=family != "3.8"),
                          Overlay("idle", muted=True), Overlay("run", alpha=.4, additive=True))
                actor.set_mixer(layers)
                command = ("motion_layers", spine_mix.data(layers))
                self.assertIn(command, actor.clone()._changes())
                async with actor.session() as session:
                    if os.environ.get("FUWAMADO_CHECK_TRACK_SEEK"):
                        self.assertTrue(session.info.get("seek_overlays"))
                    plain = await animation_render.checked_frame(session, 0, ("physics", False), ("seek", .25))
                    await animation_render.checked_frame(session, 0, command, ("seek", 0))
                    direct = await animation_render.checked_frame(session, .25)
                    self.assertEqual(direct.state["overlays"], {"1": "walk", "3": "run"})
                    assert_render(self, plain.image(), direct.image(), changed=True)
                    await animation_render.checked_frame(session, 0, ("seek", .6))
                    scrub = await animation_render.checked_frame(session, 0, ("seek", .25))
                    self.assertFalse(scrub.events)
                    self.close_pixels(direct.image(), scrub.image())
                    again = await animation_render.checked_frame(session, 0, ("document", []), ("physics", False), ("animation", "idle", False), ("seek", .25))
                    self.close_pixels(direct.image(), again.image())
                    clear = await animation_render.checked_frame(session, 0, ("motion_layers", []))
                    self.assertEqual(clear.state["overlays"], {})
                    self.close_pixels(plain.image(), clear.image())
                    # Rotations in 3.8/4.0 remember their prior turns. Include a full
                    # natural loop, where drawing twice can also darken every edge.
                    layer = ("motion_layers", spine_mix.data((Overlay("run", alpha=.45),)))
                    await animation_render.checked_frame(session, 0, ("animation", "walk", True, 0), layer)
                    playing = []
                    for _ in range(24):
                        frame = await animation_render.checked_frame(session, .05)
                        playing.append((frame.state["time"], frame.image()))
                    for timestamp, image in playing:
                        paused = await animation_render.checked_frame(session, 0, ("seek", timestamp))
                        self.close_pixels(image, paused.image())
                output = await animation_render.export(actor, None, animation_render.ExportOptions("pose", 172, 200, start=.25))
                self.close_pixels(output, direct.image())
        if not tested:
            self.skipTest("needs local Spineboy samples and bridges")
