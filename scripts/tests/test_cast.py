"""Mixed-model timeline, exact compositing and renderer cleanup."""
import asyncio
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from PIL import Image
from render_checks import assert_render, encoder_inputs

from app.core.animation_batch import Clip
from app.core.animation_render import ExportOptions, Inspection, ScrubSession, SourceFileError
from app.core.cast import Cast, Layer, Mark, Source
from app.core.cast_render import Cache, frames, open_source, place
from app.core.models import LIVE2D, SPINE
from app.core.montage import Take
from app.presentation.cast_edit import Draft
from app.spine import EditorSpine

CLIP = Clip("wave", "Wave", 1., "wave", "local.wav")
MAIN = Source("Dancer", SPINE, (CLIP,))
SECOND = Source("Visitor", LIVE2D, (CLIP,), ("Smile",), object(), "/not/serialized")
BASE = Layer(MAIN, Take.full(CLIP))
EXTRA = Layer(SECOND, Take.full(CLIP))
SIZE = (64, 48)


class CompositionTests(unittest.IsolatedAsyncioTestCase):
    def test_keyed_lifetimes_and_audio(self):
        layer = replace(EXTRA, take=Take(CLIP, .1, .9, 2., True), delay=.5, plays=3, hold=.3, intro=.2, outro=.4,
                        marks=(Mark(0., -.5, ease="linear"), Mark(1., .5, alpha=.5))).checked()
        self.assertAlmostEqual(layer.end, 2.)
        self.assertAlmostEqual(layer.pose(.5).alpha, 0.)
        self.assertAlmostEqual(layer.pose(1.25).alpha, .75)
        self.assertAlmostEqual(layer.pose(1.25).x, 0.)
        self.assertAlmostEqual(layer.pose(2.).alpha, 0.)
        self.assertAlmostEqual(layer.sample(.9), .9, places=5)
        self.assertAlmostEqual(layer.sample(.96), .78)
        self.assertAlmostEqual(layer.sample(1.95), .1)
        cues = Cast((layer,), SIZE).checked().sounds
        self.assertEqual(len(cues), 3)
        self.assertTrue(all(c.reverse and c.speed == 2. for c in cues))
        self.assertAlmostEqual(cues[2].at, 1.3)
        self.assertAlmostEqual(cues[2].fade_out, .1)
        self.assertFalse(Cast((layer.change(mute=True),), SIZE).sounds)
        self.assertAlmostEqual(layer.change(speed=4.).at(.95).x, 0.)

    def test_recipe_matches_only_selected_sources_and_limits_simultaneous_tracks(self):
        scene = Cast((BASE, replace(EXTRA, look="Smile", mirror=True, blend="screen")), SIZE).checked()
        raw = scene.data()
        self.assertNotIn(SECOND.path, str(raw))
        self.assertNotIn("local.wav", str(raw))
        raw["sources"][0]["path"] = "ignore"
        self.assertEqual(Cast.read(raw, MAIN, (SECOND,)), scene)
        with self.assertRaises(ValueError):
            Cast.read(raw, MAIN)
        for key, value in (("source", -1), ("keys", [[]]), ("clip", "missing"), ("plays", True), ("plays", 1000),
                           ("speed", 0.), ("look", "unknown"), ("fadeIn", 1.5), ("mirror", 1), ("delay", float("nan"))):
            with self.subTest(key=key), self.assertRaises(ValueError):
                data = scene.data()
                data["layers"][1][key] = value
                Cast.read(data, MAIN, (SECOND,))
        with self.assertRaises(ValueError):
            Cast((BASE,) * 5, SIZE).checked()
        Cast((BASE,) * 4 + (BASE.change(delay=1.),), SIZE).checked()
        with self.assertRaises(ValueError):
            Cast((replace(BASE, visible=False),), SIZE).checked()

    def test_layout_edits_undo_and_keyed_placement(self):
        draft = Draft(Cast((BASE,), SIZE))
        draft.add(SECOND)
        draft.seek(.25)
        draft.pan(.08, .2, static=True)
        draft.pan(.02, 0., static=True)
        self.assertEqual(len(draft.layer.marks), 1)
        self.assertAlmostEqual(draft.layer.marks[0].x, .28)
        draft.undo()
        self.assertAlmostEqual(draft.layer.marks[0].x, .18)
        draft.undo(True)
        draft.place(alpha=.25)
        draft.edit(speed=2., delay=.5)
        self.assertTrue(draft.at_key)
        self.assertAlmostEqual(draft.time, .625)
        draft.duplicate(after=True)
        self.assertAlmostEqual(draft.time, 1.)
        draft.reorder(-1)
        draft.remove()
        draft.arrange()
        draft.canvas(1920, 1080)
        self.assertEqual(draft.cast.size, (1920, 1080))
        self.assertEqual(len(draft.cast.layers), 2)

    def test_clipped_affine_mirror_rotation_and_soft_blends(self):
        src = Image.new("RGBA", SIZE)
        src.putpixel((8, 17), (132, 21, 255, 128))
        for mode in ("normal", "add", "multiply", "screen"):
            output = Image.new("RGBA", SIZE)
            place(output, src, replace(BASE, blend=mode, mirror=True), Mark(alpha=.5))
            value = output.getpixel((55, 17))
            self.assertEqual(value[3], 64)
            self.assertGreater(value[0], 128)
            self.assertGreater(value[2], 252)
        output = Image.new("RGBA", SIZE)
        place(output, src, BASE, Mark(angle=180))
        self.assertGreater(output.getpixel((55, 30))[3], 125)
        output = Image.new("RGBA", SIZE)
        place(output, src, BASE, Mark(x=-7, scale=10))
        self.assertIsNone(output.getbbox())
        front = Image.new("RGBA", SIZE, (255, 0, 0, 128))
        for mode, expected in (("normal", (128, 0, 127, 255)), ("add", (128, 0, 255, 255)),
                               ("screen", (128, 0, 255, 255)), ("multiply", (0, 0, 127, 255))):
            output = Image.new("RGBA", SIZE, (0, 0, 255, 255))
            place(output, front, replace(BASE, blend=mode), Mark())
            self.assertEqual(output.getpixel((0, 0)), expected)

    async def test_cancelled_scrub_drains_the_reply_before_the_next_request(self):
        entered = asyncio.Event()
        ready = asyncio.Event()
        active = []

        class Session:
            async def __aenter__(self):
                active.append(self)
                return self

            async def frame(self, delta, *commands):
                if commands:
                    entered.set()
                    await ready.wait()
                return SimpleNamespace(events=(), state={"duration": 1.}, image=lambda: commands)

            async def close(self):
                active.remove(self)

        actor = SimpleNamespace(session=Session)
        scrub = ScrubSession()
        first = asyncio.create_task(scrub.draw(actor, [], seconds=.4))
        await asyncio.wait_for(entered.wait(), 2)
        one = active[0]
        first.cancel()
        second = asyncio.create_task(scrub.draw(actor, [], seconds=.6))
        ready.set()
        with self.assertRaises(asyncio.CancelledError):
            await first
        self.assertEqual(await second, (("seek", .6),))
        self.assertEqual(active, [one])
        await scrub.close()
        self.assertEqual(active, [])
        with self.assertRaises(InterruptedError):
            await scrub.draw(actor, [], seconds=.1)

    async def test_scrub_budget_evicts_old_sessions_and_recovers_after_close(self):
        cache = Cache(reuse=True)
        first = await cache.renderer("one")
        self.assertIs(first, await cache.renderer("one"))
        for i in range(4):
            await cache.renderer(i)
        self.assertTrue(first._closed)
        await cache.close()
        self.assertFalse(cache.sessions)
        self.assertIsNot(first, await cache.renderer("one"))
        await cache.close()

    async def test_cache_does_not_leak_or_share_distinct_poses(self):
        calls, closed = [], []
        cast = Cast((BASE, EXTRA), SIZE)
        cache = Cache(4 * 64 * 48)

        async def stream(layer, size, positions):
            calls.append(positions)

            async def generate():
                try:
                    for _ in positions:
                        yield Image.new("RGBA", size, (0, 255, 0, 100))
                finally:
                    closed.append(layer)

            return generate()

        async def picture(t, shot=cast):
            out = frames(shot, [t], SIZE, stream, lambda: False, cache=cache)
            async with asyncio.timeout(2):
                return [image async for image in out]

        await picture(0)
        await picture(0, Cast((EXTRA.edit(0., x=.2), BASE), SIZE))
        self.assertEqual(len(calls), 2)
        await picture(.15)
        await picture(.2)
        self.assertEqual(len(cache.rows), 4)
        self.assertEqual(len(closed), len(calls))
        out = frames(cast, [0., .1, .2], SIZE, stream, lambda: False)
        await anext(out)
        self.assertEqual(len(calls) - len(closed), 2)
        await out.aclose()
        self.assertEqual(len(closed), len(calls))

    async def test_real_mixed_cast_decoded_pixels_and_protection(self):
        spine = ROOT / ".models/spine/4.2/spineboy/spineboy-pro.json"
        live = ROOT / ".models/live2d/Haru/Haru.model3.json"
        if not (live.exists() and spine.exists() and anim.available(SPINE, family="4.2") and anim.available(LIVE2D)):
            self.skipTest("Local Spineboy, Haru and both renderers required.")
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        live = Path(shutil.copytree(live.parent, Path(sandbox.name) / "Haru")) / live.name
        first, second = await open_source(spine), await open_source(live)
        primary = Source(first.name, first.kind, first.clips)
        actor = EditorSpine(spine, atlas=list(first.model.atlas), inspect_pose=False, animation="walk", loop=False)
        left = Layer(primary, Take(primary.motion("walk"), 0., .45), marks=(Mark(x=-.22, scale=.66),), plays=2)
        right = Layer(second, Take(second.motion("Idle[0]"), .1, .8, reverse=True),
                      (Mark(0., .2, scale=.9), Mark(1., .25, scale=.8, angle=-10)), delay=.1, intro=.1, look=second.looks[0])
        cast = Cast((left, right), (256, 144)).checked()
        options = ExportOptions("apng", *cast.size, fps=10., end=.8)
        with tempfile.TemporaryDirectory() as tmp:
            preview = await cast.export(actor, None, replace(options, inspect=Inspection(4)))
            with encoder_inputs() as inputs:
                movie = await cast.export(actor, Path(tmp) / "mixed.apng", options)
            self.assertEqual(len(inputs), 8)
            with Image.open(movie) as out:
                self.assertEqual(out.n_frames, 8)
                first = out.convert("RGBA")
                self.assertIsNone(first.crop((160, 0, 256, 144)).getbbox())
                for i, frame in enumerate(inputs):
                    out.seek(i)
                    self.assertEqual(out.convert("RGBA").tobytes(), frame.tobytes())
                assert_render(self, inputs[4], preview)
                self.assertTrue(preview.crop((0, 0, 96, 144)).getbbox())
                self.assertTrue(preview.crop((160, 0, 256, 144)).getbbox())
            texture = next(live.parent.rglob("*.png"))
            with self.assertRaises(SourceFileError):
                await cast.export(actor, texture, ExportOptions("pose", *cast.size))
