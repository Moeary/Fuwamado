"""Composition order, color math, timestamps and real renderer/encoder integration."""
import tempfile
import unittest
from contextlib import aclosing
from dataclasses import replace
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from PIL import Image
from render_checks import assert_render, encoder_inputs

from app.core.animation_batch import Clip
from app.core.animation_render import ExportOptions, SourceFileError, export
from app.core.loading import load_model
from app.core.montage import Reel, Take, transition
from app.live2d import EditorLive2D
from app.presentation.montage_edit import Arrangement, Draft
from app.spine import EditorSpine
from app.studio.animation_editing import AnimationEditingError
from app.studio.camera import Key, Track


class MontageTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clips = (Clip("a", "A", 3.), Clip("b", "B", 2.))
        self.first = Take(self.clips[0], .25, 2.25, speed=2.)
        self.second = Take(self.clips[1], .25, 1., reverse=True, transition="dissolve", overlap=.25)
        self.reel = Reel.build((self.first, self.second, self.first))
        self.samples, self.active, self.maximum = [], set(), 0

    async def open(self, take, times):
        self.samples.append((take, times))

        async def render():
            self.active.add(take)
            self.maximum = max(self.maximum, len(self.active))
            try:
                for t in times:
                    v = round(t * 100)
                    yield Image.new("RGBA", (4, 4), (v, 0, 0, 255) if take is self.first else (0, v, 0, 255))
            finally:
                self.active.remove(take)
        return render()

    async def test_schedule_overlap_and_reverse(self):
        self.assertEqual(self.reel.duration, 2.5)
        images = [image.getpixel((0, 0)) async for image in self.reel.frames([i / 8 for i in range(20)], self.open, lambda: False)]
        self.assertEqual(self.maximum, 2)
        self.assertFalse(self.active)
        self.assertEqual(len(images), 20)
        self.assertEqual(images[0], (25, 0, 0, 255))
        self.assertEqual(images[6], (175, 0, 0, 255))
        self.assertEqual(images[7], (100, 44, 0, 255))
        self.assertEqual(images[8], (0, 75, 0, 255))
        self.assertEqual(images[12], images[0])
        self.assertEqual([len(samples) for _, samples in self.samples], [8, 6, 8])
        self.assertAlmostEqual(self.samples[1][1][0], 1., delta=2e-6)
        self.assertEqual(self.samples[1][1][-1], .375)

    async def test_preview_early_close_and_cancel_close_all_renderers(self):
        async with aclosing(self.reel.frames([.85, .86], self.open, lambda: False)) as frames:
            await anext(frames)
            self.assertEqual(len(self.active), 2)
        self.assertFalse(self.active)
        with self.assertRaises(InterruptedError):
            async for _ in self.reel.frames([.85, .86, 1.2], self.open, lambda: bool(self.active)):
                pass
        self.assertFalse(self.active)

    def test_recipe_lookup_ignores_external_paths(self):
        data = self.reel.data()
        item = data["takes"][0]
        item["sound"] = "/invalid"
        self.assertEqual(Reel.read(data, self.clips), self.reel)
        for field, value in (("speed", 0), ("end", 4), ("start", -1), ("end", float("nan")), ("transition", "bad"),
                             ("motion", "unknown"), ("overlap", -1), ("reverse", 2), ("mute", "no"), ("gain", 8)):
            with self.subTest(field=field), self.assertRaises((ValueError, AnimationEditingError)):
                Reel.read({**data, "takes": [{**item, field: value}]}, self.clips)
        with self.assertRaises(ValueError):
            Reel.build([self.first, self.second, replace(self.first, transition="wipe", overlap=.51)])
        with self.assertRaises(ValueError):
            Reel.build([self.first] * 257)

    def test_draft_changes_and_recipe_protection(self):
        draft = Draft(Arrangement((self.first,)))
        second = draft.commit(draft.current.insert(self.second))
        self.assertEqual(second.current.selected, 1)
        self.assertEqual(second.undo().current, draft.current)
        self.assertEqual(second.undo().redo().current, second.current)
        self.assertEqual(second.typed("speed", "nan").parsed()[1], "number")
        self.assertEqual(second.typed("gain", "-2").parsed()[1], "rate")
        self.assertEqual(second.typed("start", "2").parsed()[1], "range")
        self.assertEqual(second.typed("overlap", "0.76").parsed()[1], "overlap")
        self.assertEqual(second.typed("overlap", "0.7").undo(), second)
        changed, issue = second.typed("speed", "2.25").parsed()
        self.assertFalse(issue)
        self.assertEqual(changed.move(-1).rows[0].speed, 2.25)
        self.assertEqual(changed.remove(), draft.current)
        with tempfile.TemporaryDirectory() as out:
            path = Path(out) / "sequence.json"
            self.reel.save(path)
            self.assertEqual(Reel.load(path, self.clips), self.reel)
            Reel.build(changed.rows).save(path)
            self.assertEqual(Reel.load(path, self.clips).sections[1].take.speed, 2.25)
            path.write_bytes(b"not an animation recipe")
            with self.assertRaises(SourceFileError):
                self.reel.save(path)
            self.assertEqual(path.read_bytes(), b"not an animation recipe")

    def test_alpha_blending_and_wipes(self):
        a = Image.new("RGBA", (16, 2), (255, 0, 0, 255))
        b = Image.new("RGBA", (16, 2), (0, 0, 255, 0))
        mix = transition(a, b, "dissolve", .5)
        self.assertEqual(mix.getpixel((0, 0)), (255, 0, 0, 127))
        self.assertIsNone(transition(a, b, "dip", .5).getbbox())
        for kind, expected in (("wipe", (4, 0, 16, 2)), ("slide", (0, 0, 12, 2))):
            self.assertEqual(transition(a, b, kind, .25).getbbox(), expected)
            self.assertIs(transition(a, b, kind, 0), a)
            self.assertIs(transition(a, b, kind, 1), b)

    async def test_native_viewer_sequence_exact_preview_and_file(self):
        done = []
        for kind, path in (("live2d", ROOT / ".models/live2d/Haru/Haru.model3.json"),
                           ("spine", ROOT / ".models/spine/4.2/spineboy/spineboy-pro.json")):
            size = {"width": 144, "height": 192, "pixel_ratio": 1, "loop": False}
            if not path.exists() or not anim.available(kind, **({"family": "4.2"} if kind == "spine" else {})):
                continue
            done.append(kind)
            if kind == "live2d":
                a, b = Clip("Idle[0]", "A", 1., ("Idle", 0)), Clip("TapBody[0]", "B", 1., ("TapBody", 0))
                actor = EditorLive2D(path, motion=a.motion, auto_blink=False, auto_breath=False, physics=False, **size)
            else:
                a, b = Clip("walk", "A", .6, "walk"), Clip("jump", "B", .6, "jump")
                actor = EditorSpine(path, animation=a.motion, atlas=list(load_model(path).atlas), **size)
            actor.set_cameras({a.key: Track((Key(0., .85), Key(.5, 1.5, .25, -.1)))})
            reel = Reel.build([Take(a, .125, .5), Take(b, .125, .5, reverse=True, transition="dissolve", overlap=.125)])
            span = ExportOptions("apng", 144, 192, fps=16, start=.0625, end=.625)
            frames = []
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                await reel.export(actor, None, span, keep_view=True, on_frame=frames.append)
                with encoder_inputs() as inputs:
                    target = await reel.export(actor, Path(tmp) / "out.png", span, keep_view=True)
                self.assertEqual(len(frames), 9)
                self.assertEqual(len(inputs), 9)
                with Image.open(target) as picture:
                    self.assertEqual(picture.n_frames, len(frames))
                    for i, expected in enumerate(frames):
                        picture.seek(i)
                        # APNG must preserve every byte of the actual render.
                        self.assertEqual(picture.convert("RGBA").tobytes(), inputs[i].tobytes())
                        assert_render(self, inputs[i], expected)
                manual = await export(actor, None, replace(span, format="pose", start=.1875), keep_view=True, motion=a.motion)
                assert_render(self, frames[0], manual)
                assert_render(self, frames[0], frames[-1], changed=True)
                previous = target.read_bytes()
                progress = []
                with self.assertRaises(InterruptedError):
                    await reel.export(actor, target, span, keep_view=True, progress=progress.append,
                                      cancelled=lambda progress=progress: bool(progress) and progress[-1] > .1)
                self.assertEqual(previous, target.read_bytes())
        if not done:
            self.skipTest("needs local Spine or Cubism samples and runtime")
