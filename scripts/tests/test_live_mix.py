"""Composable motion layers, deterministic procedural tracks and Cubism file round trips."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from isolation import ROOT, isolate

isolate()

from studio.test_live2d_editor_session import make_model

from app.core import recipes
from app.live2d.mixing import Layer, Mix
from app.studio.live2d_editor_session import Live2DEditorSession

X = "ParamAngleY"
EYES = "ParamEyeLOpen", "ParamEyeROpen"
BREATH = "PARAM_BREATH"
HARU = ROOT / ".models/live2d/Haru/Haru.model3.json"


class MixingTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        model = make_model(self.root / "source")
        inventory = model.parent / "live2d_parameter_inventory.json"
        data = json.loads(inventory.read_text())
        for k in (*EYES, BREATH):
            data["parameters"].append({"id": k, "min": 0, "max": 1, "default": int(k in EYES)})
        inventory.write_text(json.dumps(data))
        self.s = self.open(model)
        self.s.create_motion("Main", 2.)
        self.s.create_motion("Up", 1.)
        self.s.set_parameter_tracks("Main", {
            X: [{"time": 0., "value": 10.}],
            ("EyeBlink", "Model"): [{"time": 0., "value": .5}],
            ("PartFace", "PartOpacity"): [{"time": 0., "value": .35}],
        })
        self.s.set_parameter_tracks("Up", {X: [{"time": 0., "value": 0.}, {"time": 1., "value": 30.}]})

    def open(self, path):
        session = Live2DEditorSession(path)
        self.addCleanup(session.close)
        return session

    def test_layers_mask_timing_and_mute(self):
        layer = Layer("motion", "Up", weight=.5, start=.25, end=1.75, fade_in=.5, fade_out=.5)
        mix = Mix(self.s, "Main", (layer,))
        self.assertEqual(mix.pose(.1)[X], 10)
        self.assertEqual(mix.pose(.5)[X], 10 * .75 + .25 * 7.5)
        self.assertEqual(mix.pose(.75)[X], 12.5)
        self.assertEqual(mix.pose(1.5)[X], mix.pose(.5)[X])
        self.assertEqual(mix.pose(2)[X], 10)
        rev = Layer("motion", "Up", offset=.25, speed=.5, reverse=True, repeat=False, additive=True)
        mix = Mix(self.s, "Main", (rev, replace(layer, muted=True)))
        self.assertEqual(mix.pose(.5)[X], 25)
        self.assertEqual(mix.pose(2.)[X], 10)
        self.assertEqual(mix.frame(0.)[2], {X})
        self.assertEqual(mix.pose(0.)[X], 30)

    async def test_blink_does_not_double_linked_group_or_drop_other_keys(self):
        s = self.s
        original = copy.deepcopy(s.project._animation("Main"))
        layers = (Layer("breath", period=2), Layer("blink", mask=(EYES[0],), period=2))
        mix = Mix(s, "Main", layers)
        self.assertEqual(mix.pose(.5)[EYES[0]], .5)
        self.assertEqual(mix.pose(1.)[EYES[0]], 0.)
        self.assertEqual(mix.pose(1.)[EYES[1]], .5)
        self.assertEqual(mix.pose(1.)[BREATH], 1.)
        baked = await mix.sample(48)
        self.assertEqual(baked.flattened, ("EyeBlink",))
        self.assertEqual(set(baked.values), {*EYES, BREATH})
        curves = baked.curves(s, .001)
        baked.commit(s, "Together", curves)
        self.assertEqual(s.project._animation("Main"), original)
        self.assertEqual([c for c in original["Curves"] if c["Target"] != "Model"],
                         [c for c in s.project._animation("Together")["Curves"] if c["Id"] == X or c["Target"] == "PartOpacity"])
        s.undo()
        self.assertNotIn("Together", s.project.motions)
        s.redo()
        reopened = self.open(s.save_copy(self.root / "new")["model_path"])
        for t in baked.times:
            goal = mix.pose(t)
            for key, value in reopened.pose_at("Together[0]", t).items():
                self.assertAlmostEqual(value, goal[key], delta=.00101)

    async def test_neutral_gaze_and_loop_with_no_original_motion(self):
        layer = Layer("gaze", points=((0., -1., 1.), (1., 0., -1.), (2., -1., 1.)), head=.8)
        mix = Mix(self.s, "", (layer,), 2.)
        self.assertEqual(mix.pose(.5)[X], 0)
        self.assertEqual(mix.pose(1.)[X], -24)
        self.assertEqual(mix.pose(.25)[X], 16.5)
        baked = await mix.sample(30)
        baked.commit(self.s, "Look", baked.curves(self.s, 0.))
        self.assertEqual(self.s.pose_at("Look", 1.)[X], -24)
        self.assertTrue(self.s.project.motions["Look"]["Meta"]["Loop"])
        self.assertEqual(self.s.pose_at("Look", 0.), self.s.pose_at("Look", 2.))

    async def test_preset_validation_cancel_and_limits(self):
        layer = Layer("wave", X, period=2)
        mix = Mix(self.s, "", (layer,))
        path = self.root / "sample.mix.json"
        recipes.save(path, mix.data())
        self.assertEqual(Mix.read(self.s, "", recipes.read(path)).layers, mix.layers)
        for bad in ({"start": True}, {"head": float("nan")}, {"mask": ["typo"]}, {"points": [[0., 1., 2.]]},
                    {"points": [[0., 0., 0.], [0., 0., 0.]]}, {"offset": -1}, {"source": []},
                    {"end": 5}, {"weight": 1.1}, {"period": 0.}, {"speed": -1.}, {"file": "secret"}):
            data = mix.data()
            data["layers"][0].update(bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Mix.read(self.s, "", data)
        with self.assertRaises(InterruptedError):
            await mix.sample(30., cancelled=lambda: True)
        with self.assertRaises(ValueError):
            await Mix(self.s, "", (layer,), 300).sample(60.)
        with self.assertRaises(ValueError):
            Mix(self.s, "", (layer,) * 17)

    @unittest.skipUnless(HARU.exists(), "requires local Cubism sample")
    async def test_haru_reopen_preserves_main_entry_and_sampled_motion(self):
        s = self.open(HARU)
        main = next(name for name in s.project.motions if s.sound(name))
        other = next(name for name in s.project.motions if name != main)
        mix = Mix(s, main, (Layer("motion", other, weight=.65, speed=1.5, fade_in=.12),
                            Layer("gaze", points=((0., -.6, .2), (.5, .7, -.83))),
                            Layer("blink", period=1.5)))
        baked = await mix.sample(24)
        tracks = baked.curves(s, .0005)
        self.assertGreater(len(tracks), 8)
        baked.commit(s, "Result", tracks)
        self.assertEqual(s.sound(main), s.sound("Result"))
        dest = self.open(s.save_copy(self.root / "out")["model_path"])
        self.assertEqual(Path(dest.sound("Result[0]")).read_bytes(), Path(s.sound(main)).read_bytes())
        for t in baked.times:
            actual = dest.pose_at("Result[0]", t)
            goal = mix.pose(t)
            for k in tracks:
                p = s._parameters_by_id[k]
                # Cubism clips authored values at the rig limits.
                expected = min(p["max"], max(p["min"], goal[k]))
                self.assertAlmostEqual(actual[k], expected, delta=.00051 * (p["max"] - p["min"]) + .00001)
