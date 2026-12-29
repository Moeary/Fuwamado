"""Non-destructive model, part and mesh colors in the Cubism renderer and editor metadata."""
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from PIL import Image
from studio.test_live2d_editor_session import make_model

from app.core.animation_render import ExportOptions, checked_frame, export
from app.core.motion_edit import Timing, configure
from app.core.schemes import Scheme, Schemes
from app.live2d import EditorLive2D
from app.presentation.clip_edit import extract
from app.studio import live2d_colors as paint
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_recovery import capture_recovery
from app.studio.live2d_colors import MODEL, NEUTRAL, Key, Strip
from app.studio.live2d_editor_session import Live2DEditorSession

HARU = ROOT / ".models/live2d/Haru/Haru.model3.json"
RED = (1., .1, .2, .1, .05, 0.)
BLUE = (.1, .1, .94, 0., .1, .35)
STILL = (Strip(("part", "PartFace"), (Key(0., BLUE),)),)
TRACK = Strip(MODEL, (Key(0., RED, "smooth"), Key(1., BLUE, "hold"), Key(2., NEUTRAL)))


class ColorsTest(unittest.TestCase):
    def test_tween_and_cut(self):
        self.assertEqual(paint.read(paint.data(STILL), 0.), STILL)
        self.assertEqual(TRACK.at(1.6), BLUE)
        self.assertEqual(TRACK.at(2.), NEUTRAL)
        cut = TRACK.cut(.2, 1.8)
        for i in range(161):
            for x, y in zip(cut.at(i / 100), TRACK.at(.2 + i / 100), strict=True):
                self.assertAlmostEqual(x, y)
        for bad in (None, [1], paint.data([TRACK]) * 2, paint.data([Strip(MODEL, (Key(-1, RED),))]),
                    paint.data([Strip(("part", ""), (Key(0., RED),))])):
            with self.assertRaises(AnimationEditingError):
                paint.read(bad)

    def test_saved_and_recovered_motion_slots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = make_model(root / "source")
            doc = Live2DEditorSession(model)
            try:
                doc.create_motion("Look", 2.)
                doc.set_keyframes("Look", "ParamAngleY", [{"time": 0, "value": 7}, {"time": 2., "value": 20}])
                before = doc._signature()
                paint.apply(doc, "Look", STILL, (TRACK,))
                self.assertNotEqual(doc._signature(), before)
                doc.undo()
                self.assertEqual(doc._signature(), before)
                doc.redo()
                doc.clone_motion("Look", "Move")
                doc.move_motion("Move", "Move2")
                self.assertEqual(paint.tracks(doc.project, "Move2"), (TRACK,))
                extract(doc, "Look", "Brief", .2, .8)
                configure(doc, "Brief", Timing(1.2, 25, False), stretch=True)
                colors = paint.tracks(doc.project, "Brief")
                for x, y in zip(colors[0].at(.9), TRACK.at(.65), strict=True):
                    self.assertAlmostEqual(x, y)
                recovery = capture_recovery(doc, "live2d")
                saved = doc.save_copy(root / "copy")["model_path"]
                try:
                    restored = recovery.write(root / "recovery")
                finally:
                    recovery.close()
                for copy in (saved, restored):
                    palette, shots = paint.catalog(copy)
                    self.assertEqual(palette, STILL)
                    self.assertEqual(shots["Move2[0]"], (TRACK,))
                    self.assertEqual(shots["Brief[0]"], colors)
                    again = Live2DEditorSession(copy)
                    try:
                        self.assertEqual(paint.read(again.project.colors), STILL)
                        self.assertIn("Brief", str(again.project.settings))
                        self.assertIn(colors, [paint.tracks(again.project, name) for name in again.project.motions])
                    finally:
                        again.close()
                profiles = Schemes(root / "schemes.json")
                scheme = Scheme("blue", colors=STILL)
                profiles.save(str(model), scheme)
                self.assertEqual(profiles.of(str(model)), (scheme,))
            finally:
                doc.close()


@unittest.skipUnless(HARU.is_file() and anim.available("live2d"), "needs local Cubism and Haru")
class ColorRuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_inheritance_reset_playback_and_encoded_frames(self):
        actor = EditorLive2D(HARU, motion=("Idle", 0), auto_blink=False, auto_breath=False, physics=False,
                             width=180, height=240, pixel_ratio=1, loop=False)
        async with actor.session() as session:
            before = await checked_frame(session, 0.)
            targets = [("part", part) for part in session.info["parts"]]
            layers = [("layer", layer) for layer in session.info["drawables"]]
            parts = paint.change((), targets, 0., Key(0., RED))
            both = paint.change(parts, layers, 0., Key(0., BLUE))
            red = await checked_frame(session, 0., ("swatches", paint.values(parts)))
            blue = await checked_frame(session, 0., ("swatches", paint.values(both)))
            self.assertNotEqual(before.pixels, red.pixels)
            self.assertNotEqual(blue.pixels, red.pixels)
            self.assertEqual((await checked_frame(session, 0., ("swatches", paint.values(parts)))).pixels, red.pixels)
            self.assertEqual((await checked_frame(session, 0., ("swatches", []))).pixels, before.pixels)
        actor.set_palette((), {"Idle[0]": (TRACK,)})
        clone = actor.clone()
        self.assertIn("palette", {c[0] for c in clone._changes()})
        async with actor.session() as session:
            await checked_frame(session, 0.)
            await checked_frame(session, 0., *actor._take_commands())
            middle = await checked_frame(session, 0., ("seek", .32))
        async with actor.session() as session:
            await checked_frame(session, 0.)
            value = TRACK.at(.32)
            await checked_frame(session, 0., ("tint", (*value[:3], 1.), value[3:]))
            manual = await checked_frame(session, 0., ("seek", .32))
            self.assertEqual(manual.pixels, middle.pixels)
        pose = await export(clone, None, ExportOptions("pose", 180, 240, start=.32))
        self.assertEqual(pose.tobytes(), manual.image().tobytes())
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "test.png"
            options = ExportOptions("apng", 180, 240, start=.32, end=.42, fps=20)
            saved_path = await export(clone, target, options)
            with Image.open(saved_path) as saved:
                self.assertEqual(saved.convert("RGBA").tobytes(), pose.tobytes())
