"""Timing checks against actual decoders. Only generated noise is used as a signal."""
import asyncio
import json
import random
import shutil
import subprocess
import tempfile
import unittest
import wave
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from isolation import isolate

isolate()

import numpy as np
from PIL import Image

from app.core.animation_batch import Clip
from app.core.animation_render import ExportOptions, _write
from app.core.montage import Reel, Take
from app.studio.animation_export import video_encoder
from app.studio.soundtrack import Soundtrack, bundled_sound


def signal(path, *, rate=24000):
    noise = random.Random(2026).randbytes(rate)
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", ""))
        # 1.5 seconds, with one half-second burst in the middle.
        out.writeframes(bytes(rate) + noise + bytes(rate))
    return path


async def encode(options, target):
    async def frames():
        for _ in options.timeline():
            yield Image.new("RGBA", (32, 32), (90, 100, 110, 128))
    return await _write(frames(), target, options, lambda _: None, lambda: False)


class SoundtrackTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.audio = signal(self.root / "测试 1.wav")
        self.options = ExportOptions("mp4", 32, 32, fps=20, start=.25, end=2.25, speed=2,
                                     audio_path=str(self.audio), audio_offset=.25, audio_gain=.5)

    def test_audio_input_checks_paths_and_settings(self):
        opt = self.options
        for item in (replace(opt, audio_gain=float("nan")), replace(opt, audio_offset=float("inf")),
                     replace(opt, audio_path="https://invalid.example.com/a.wav"), replace(opt, speed=.006)):
            self.assertEqual(item.problem(), "audio")
            self.assertFalse(replace(item, format="png").problem())
        args = Soundtrack(str(self.audio), 0, 1, .125, 8).args("webm")
        self.assertEqual(args[args.index("-filter:a") + 1].count("atempo=0.5"), 3)
        self.assertIn("file", args)
        player = SimpleNamespace(src=self.root / "m.json", sounds={"a": self.audio})
        self.assertEqual(bundled_sound(player, "a"), str(self.audio.resolve()))
        player.src = self.root / "sub" / "m.json"
        self.assertEqual(bundled_sound(player, "a"), "")
        per_motion = replace(opt, audio_motion=True)
        self.assertIsNone(Clip("b", "B", 1).full(per_motion).audio)
        self.assertEqual(Clip("a", "A", 1, sound=str(self.audio)).full(per_motion).audio.path, str(self.audio))

    def test_embedded_audio_timing(self):
        ffmpeg = shutil.which("ffmpeg")
        probe = shutil.which("ffprobe")
        if not ffmpeg or not probe:
            self.skipTest("Needs ffmpeg and ffprobe")
        for fmt in ("mp4", "webm", "mov"):
            if video_encoder(ffmpeg, fmt) is None:
                continue
            # Expected windows on the movie clock, after offset, range and tempo.
            for n, (offset, speed, early, middle, late) in enumerate([
                    (.25, 2, .12, .35, .61), (.5, 1, .60, 1, 1.37), (-.45, .5, None, .24, .85),
                    (5, 1, .12, None, .75), (-3, 1, .12, None, .75)]):
                with self.subTest(fmt=fmt, offset=offset, speed=speed):
                    options = replace(self.options, format=fmt, audio_offset=offset, speed=speed)
                    path = asyncio.run(encode(options, self.root / f"export{n}.{fmt}"))
                    info = json.loads(subprocess.check_output([probe, "-v", "error", "-show_streams", "-show_format",
                                                               "-of", "json", str(path)]))
                    self.assertEqual([s["codec_type"] for s in info["streams"]], ["video", "audio"])
                    if fmt == "mov":
                        self.assertEqual([s["codec_name"] for s in info["streams"]], ["prores", "pcm_s24le"])
                    self.assertAlmostEqual(float(info["streams"][1].get("start_time", 0)), 0, delta=.04)
                    self.assertAlmostEqual(float(info["format"]["duration"]), options.output_seconds, delta=.06)
                    buf = subprocess.check_output([ffmpeg, "-v", "error", "-xerror", "-i", str(path), "-map", "0:a",
                                                   "-f", "s16le", "-ac", "1", "-ar", "8000", "-"])
                    pcm = np.frombuffer(buf, "<i2").astype(float)
                    self.assertAlmostEqual(len(pcm) / 8000, options.output_seconds, delta=.06)

                    def rms(t, pcm=pcm):
                        pos = round(t * 8000)
                        return np.sqrt(np.mean(pcm[pos - 240:pos + 240] ** 2))
                    if early is not None:
                        self.assertLess(rms(early), 60)
                    if middle is not None:
                        self.assertGreater(rms(middle), 600)
                    self.assertLess(rms(late), 60)

    def test_montage_fades_reverse_speed_and_subrange(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or video_encoder(ffmpeg, "mp4") is None:
            self.skipTest("Needs ffmpeg")
        clip = Clip("walk", "Walk", 2., sound=str(self.audio))
        reel = Reel.build((Take(clip, 0., 1.), Take(clip, 0., 1., transition="dissolve", overlap=.25, reverse=True),
                           Take(clip, 0., 1.5, speed=2.), Take(clip, .25, .75, mute=True)))
        # The second burst starts at .75 instead of 1.25 because it plays backwards.
        self.assertEqual(len(reel.sounds), 3)
        for i, (start, speed, offset) in enumerate(((0., 1., 0.), (.2, 2., .1), (.25, .75, -.10))):
            options = replace(self.options, audio_path="", audio_motion=True, audio_cues=reel.sounds,
                              start=start, end=3., speed=speed, audio_offset=offset)
            path = asyncio.run(encode(options, self.root / f"mix{i}.mp4"))
            buf = subprocess.check_output([ffmpeg, "-v", "error", "-xerror", "-i", str(path),
                                           "-map", "0:a", "-f", "s16le", "-ac", "1", "-ar", "16000", "-"])
            pcm = np.frombuffer(buf, "<i2").astype(float)
            self.assertAlmostEqual(len(pcm) / 16000, options.output_seconds, delta=.05)
            for t in (.42, .65, .88, 1.15, 1.45, 1.86, 2.12, 2.41, 2.7):
                pos = round((t + offset - start) / speed * 16000)
                rms = np.sqrt(np.mean(pcm[pos - 170:pos + 170] ** 2))
                with self.subTest(start=start, time=t):
                    if .50 < t < 1.25 or 2. < t < 2.25:
                        self.assertGreater(rms, 600)
                    else:
                        self.assertLess(rms, 70)

    def test_bad_audio_does_not_replace_a_video(self):
        if video_encoder(shutil.which("ffmpeg"), "mp4") is None:
            self.skipTest("Needs ffmpeg")
        self.audio.write_bytes(b"not audio")
        target = self.root / "previous.mp4"
        target.write_bytes(b"previous")
        with self.assertRaises(RuntimeError):
            asyncio.run(encode(self.options, target))
        self.assertEqual(target.read_bytes(), b"previous")
        self.assertEqual(list(self.root.glob(".fuwamado-*")), [])
