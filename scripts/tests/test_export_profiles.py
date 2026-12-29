"""Export clock, frame inspection, delivery profiles and encoder presets."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from isolation import isolate

isolate()

from PIL import Image

from app.core.animation_render import ExportOptions, Inspection, _write
from app.core.export_profiles import Profile, Profiles
from app.core.recipes import SourceFileError
from app.studio.animation_export import _VIDEO_ENCODERS, video_encoder, video_settings, write_animation


class ProfilesTest(unittest.TestCase):
    def test_portable_subset_and_long_edge_roundtrip(self):
        source = ExportOptions("webp", 640, 480, 29.97, start=.8, end=3, speed=1.4, background="#4567AC", plays=2,
                               quality=99, lossless_webp=True, include_scene=False, include_manual=False, audio_path="/secret/voice.wav",
                               pose_values=(("ParamSecret", .42),), inspect=Inspection(2))
        linked = Profile.capture("Sample", source, True, True)
        fixed = Profile.capture("Sample", source, False, False)
        still = Profile.capture("Sample", replace(source, format="pose", trim_pose=True), False, True)
        profiles = Profiles().add(linked).merge(Profiles().add(fixed).add(still))
        self.assertEqual([p.name for p in profiles.entries], ["Sample", "Sample (2)", "Sample"])
        self.assertEqual(profiles.merge(Profiles().add(linked)), profiles)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profiles.json"
            profiles.save(path)
            raw = path.read_text()
            for field in ("voice.wav", "audio_path", "Secret", "speed", "start", "inspect", "pose_values"):
                self.assertNotIn(field, raw)
            self.assertEqual(profiles, Profiles.load(path))
            path.write_text('{"format":"model"}')
            with self.assertRaises(SourceFileError):
                profiles.save(path)
            self.assertEqual(json.loads(path.read_text()), {"format": "model"})
        active = ExportOptions(start=.2, end=5., speed=.5, audio_path="mine.wav", pose_values=(("X", .1),))
        trial = linked.apply(active, .5625)
        self.assertEqual((trial.width, trial.height), (360, 640))
        self.assertEqual((trial.background, trial.plays, trial.fps, trial.quality), ("#4567AC", 2, 29.97, 99))
        self.assertTrue(trial.include_manual and trial.lossless_webp)
        self.assertFalse(trial.include_scene)
        self.assertEqual((trial.audio_path, trial.speed, trial.start, trial.end, trial.pose_values), ("mine.wav", .5, .2, 5., (("X", .1),)))
        self.assertEqual(fixed.apply(active, .75).width, 640)
        with self.assertRaises(ValueError):
            still.apply(active, .75)

    def test_untrusted_fields_and_non_numbers(self):
        profile = Profile.capture("Preview", ExportOptions("gif"), False, True)
        for key, bad in (("fps", True), ("fps", float("inf")), ("fps", -2), ("format", []), ("format", "jpg"),
                         ("width", 4.0), ("include_scene", "yes"), ("height", 0), ("gif_threshold", 0), ("plays", -5),
                         ("audio_path", "/tmp/secret"), ("start", 123), ("background", "red")):
            row = profile.data()
            row["options"][key] = bad
            with self.subTest(field=key), self.assertRaises(ValueError):
                Profile.read(row)
        for fmt in ("pose", "gif", "webp", "apng", "png", "sheet", "mp4", "webm", "mov"):
            p = Profile.capture(fmt, ExportOptions(fmt), False, True)
            self.assertEqual(Profile.read(p.data()), p)

    def test_each_encoder_keeps_a_clean_default(self):
        for fmt, codecs in _VIDEO_ENCODERS.items():
            for codec in codecs:
                default = codec[1].copy()
                high = video_settings(codec, "high")
                small = video_settings(codec, "small")
                self.assertEqual(video_settings(codec, "standard"), codec)
                self.assertEqual(default, codec[1])
                self.assertEqual(high == small, fmt == "mov")
        self.assertEqual(ExportOptions("mp4", video_quality="unknown").problem(), "video_quality")

    def test_ffmpeg_writes_each_quality(self):
        ffmpeg = shutil.which("ffmpeg")
        with tempfile.TemporaryDirectory() as directory:
            for fmt in ("mp4", "webm"):
                if not video_encoder(ffmpeg, fmt):
                    self.skipTest("ffmpeg with video support required")
                for quality in ("small", "high"):
                    path = Path(directory) / f"{quality}.{fmt}"
                    frames = (Image.new("RGBA", (93, 59), (125, g, 98, 190)) for g in (45, 200, 150))
                    self.assertEqual(write_animation(frames, path, fmt, 29.97, ffmpeg=ffmpeg, video_quality=quality), path)
                    self.assertGreater(path.stat().st_size, 0)


class InspectionTest(unittest.IsolatedAsyncioTestCase):
    async def test_exact_and_direct_at_fractional_steps(self):
        for fmt in ("apng", "png"):
            source = ExportOptions(fmt, 32, 32, fps=25, start=.455, end=.869, speed=.94)
            full = source.timeline()
            index = len(full) - 1
            for replay in (True, False):
                options = replace(source, inspect=Inspection(index, replay))
                visited = []

                async def output(options=options, visited=visited, full=full):
                    for t in options.timeline():
                        visited.append(t)
                        yield Image.new("RGBA", (32, 32), (full.index(t), 55, 112, 78))

                preview = await _write(output(), None, options, lambda p: None, lambda: False)
                self.assertEqual(visited, full if replay else [full[index]])
                self.assertEqual(preview.getpixel((0, 0))[0], index)
                self.assertEqual(options.frames, len(full))
                self.assertEqual(options.frame_interval, source.frame_interval)
                with self.assertRaises(ValueError):
                    await _write(output(), Path("do-not-write"), options, lambda p: None, lambda: False)
            with self.assertRaises(ValueError):
                replace(source, inspect=Inspection(index + 1)).timeline()

    async def test_cancel_inspection_releases_renderer(self):
        options = ExportOptions("apng", 32, 32, inspect=Inspection(10))
        visited = []

        async def draw():
            try:
                for t in options.timeline():
                    visited.append(t)
                    yield Image.new("RGBA", (32, 32))
            finally:
                visited.append("closed")

        with self.assertRaises(InterruptedError):
            await _write(draw(), None, options, lambda p: None, lambda: len(visited) == 3)
        self.assertEqual(visited, [0, .04, .08, "closed"])
