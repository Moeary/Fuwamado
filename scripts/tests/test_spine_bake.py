"""Reopen a sampled track stack on the matching Spine runtime."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
import numpy as np

from app.core import animation_render, motion_files, spine_mix
from app.core.spine_mix import Overlay
from app.presentation import spine_bake
from app.spine import EditorSpine
from app.studio.editor_session import SpineEditorSession

SAMPLES = ROOT / ".models" / "spine"


class MixerBakeTest(unittest.IsolatedAsyncioTestCase):
    def test_phase_and_event_clocks(self):
        motion = {"events": [{"name": "a", "time": .25}, {"name": "b", "time": .75}]}
        session = SimpleNamespace(project=SimpleNamespace(_animation=lambda _key: motion), duration=lambda _key: 1.)
        layers = (Overlay("step", offset=.25, speed=2), Overlay("still", speed=0), Overlay("rev", reverse=True),
                  Overlay("once", loop=False, offset=.5), Overlay("hidden", muted=True))
        events = spine_bake._events(session, layers, 1.)
        self.assertEqual(sorted((e["time"], e["name"]) for e in events),
                         [(0., "a"), (.25, "b"), (.25, "b"), (.5, "a"), (.75, "b"), (1., "a")])
        self.assertEqual(motion["events"][0]["time"], .25)

    async def test_mixer_reopens_with_its_clock_and_original_tracks(self):
        tested = []
        for family in ("3.8", "4.0", "4.1", "4.2", "4.3"):
            model = SAMPLES / family / "spineboy" / "spineboy-pro.json"
            if not model.is_file() or not anim.available("spine", family=family):
                continue
            tested.append(family)
            with self.subTest(family=family), tempfile.TemporaryDirectory() as folder:
                session = SpineEditorSession.open(model)
                try:
                    source, _ = session.write_preview()
                    layers = (Overlay("shoot", alpha=.67, speed=.8), Overlay("idle", muted=True), Overlay("run", alpha=.22, additive=True),
                              Overlay("walk", alpha=.48, speed=1.2, offset=.05, reverse=family != "3.8"))
                    doc = SimpleNamespace(session=session, state=SimpleNamespace(skin="", mixer=layers), src=source, atlas=None)
                    before = session._signature()
                    sample = await spine_bake.sample(doc, "idle", fps=12)
                    self.assertEqual(before, session._signature())
                    dense, thin = sample.curves(0.), sample.curves(.002)
                    self.assertTrue(thin)
                    self.assertLess(sum(map(len, thin.values())), sum(map(len, dense.values())))
                    self.assertTrue(sample.events)
                    if sample.native:
                        self.assertTrue(any(k == "color" for slot, k in sample.slots))
                        self.assertTrue(bool(sample.constraints) if family != "3.8" else bool(sample.meshes))
                    else:
                        self.assertIn("slots", sample.omitted)
                    path = Path(folder, "layer.spine.json")
                    path.write_text(json.dumps(sample.payload(session, dense, "Merged")))
                    clip, = motion_files.read(path)
                    self.assertEqual(clip.settings.fps, 12)
                    sample.commit(session, "Merged", dense)
                    self.assertEqual(clip.motion, session.project._animation("Merged"))
                    session.undo()
                    self.assertEqual(before, session._signature())
                    session.redo()
                    saved = session.save_copy(Path(folder, "model"))
                finally:
                    session.close()
                again = SpineEditorSession.open(saved["model_path"])
                try:
                    self.assertEqual(again.duration("Merged"), again.duration("idle"))
                    actor = EditorSpine(again.write_preview()[0], animation="idle", loop=False, width=178, height=206, pixel_ratio=1)
                    async with actor.session() as worker:
                        times = [sample.times[i] for i in (0, 2, 5, 9, -1)]
                        await animation_render.checked_frame(worker, 0., ("physics", False), ("motion_layers", spine_mix.data(layers)))
                        original = [await animation_render.checked_frame(worker, 0., ("seek", t)) for t in times]
                        await animation_render.checked_frame(worker, 0., ("motion_layers", []), ("animation", "Merged", False, 0.))
                        for t, expected in zip(times, original, strict=True):
                            frame = await animation_render.checked_frame(worker, 0., ("seek", t))
                            if sample.native:
                                diff = np.abs(np.asarray(frame.image(), float) - np.asarray(expected.image(), float))
                                self.assertLess(diff.mean(), .07, (family, t, diff.mean()))
                            else:
                                # The bridge predates local constraint and deform inspection.
                                # A bone without IK still has the same local transform.
                                head = next(i for i, row in enumerate(again.document["bones"]) if row["name"] == "hip")
                                np.testing.assert_allclose(frame.state["bones"][head], expected.state["bones"][head], atol=.002)
                finally:
                    again.close()
        if not tested:
            self.skipTest("Needs the local Spineboy samples and their runtimes")
