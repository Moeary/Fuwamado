"""Opening pictures, folders, packages and archives, and writing animations."""
from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from packages import write_lpk
from PIL import Image

from app.core import animation_batch, animation_render, sources
from app.core.loading import load_model
from app.live2d import EditorLive2D
from app.studio import toolchain
from app.studio.animation_export import video_encoder

MODELS = ROOT / ".models"


class SourcesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.temp = self.root / "temp"
        self.pictures = self.root / "pictures"
        self.pictures.mkdir()
        for name in ("b.png", "a.png"):
            Image.new("RGBA", (4, 4), "red").save(self.pictures / name)

    def test_picture_and_folder(self):
        source = sources.open_source(self.pictures / "b.png", self.temp)
        self.assertEqual([i.name for i in source.items], ["a.png", "b.png"])
        source.dispose()
        self.assertTrue((self.pictures / "b.png").is_file())  # only disposable folders go
        self.assertEqual(len(sources.open_source(self.pictures, self.temp).items), 2)

    def test_nothing_to_show(self):
        (self.root / "empty").mkdir()
        (self.root / "notes.txt").write_text("x")
        (self.root / "bad.zip").write_bytes(b"nope")
        for name in ("empty", "notes.txt", "bad.zip"):
            with self.subTest(name), self.assertRaises(sources.SourceError):
                sources.open_source(self.root / name, self.temp)
        self.assertFalse(list(self.temp.glob("*")) if self.temp.exists() else [])

    def test_zip_names_and_escape(self):
        archive = self.root / "a.zip"
        with zipfile.ZipFile(archive, "w") as package:
            package.write(self.pictures / "a.png", "../../out.png")
            info = zipfile.ZipInfo("立绘.png".encode("gbk").decode("cp437"))
            package.writestr(info, (self.pictures / "a.png").read_bytes())
        data = archive.read_bytes()  # Python marks such names as UTF-8 but writes them so; undo both
        name = "立绘.png".encode("gbk").decode("cp437").encode()
        archive.write_bytes(data)
        self.assertIn(name, data)
        source = sources.open_source(archive, self.temp)
        self.assertEqual(len(source.items), 2)
        self.assertTrue(all(i.path.is_relative_to(source.root) for i in source.items))
        self.assertFalse((self.root / "out.png").exists())
        source.dispose()
        self.assertFalse(source.root.exists())

    def test_old_zip_names(self):
        info = zipfile.ZipInfo("x")
        info.filename, info.flag_bits = "立绘.png".encode("gbk").decode("cp437"), 0
        self.assertEqual(sources._member_name(info), "立绘.png")

    @unittest.skipUnless(shutil.which("bsdtar"), "bsdtar makes the 7z file")
    def test_7z(self):
        import subprocess

        archive = self.root / "a.7z"
        subprocess.run(["bsdtar", "-c", "--format", "7zip", "-f", archive, "-C", self.pictures, "."], check=True)
        self.assertIsNotNone(toolchain.find_archive_extractor())
        self.assertEqual(len(sources.open_source(archive, self.temp).items), 2)

    @unittest.skipUnless((MODELS / "live2d").is_dir(), "run `pixi run models` first")
    def test_package_inside_an_archive(self):
        lpk = write_lpk(MODELS / "live2d/Haru/Haru.model3.json", self.root / "haru.lpk")
        direct = sources.open_source(lpk, self.temp)
        self.assertEqual(direct.items[0].kind, "live2d")
        self.assertTrue(direct.temporary)
        with zipfile.ZipFile(self.root / "both.zip", "w") as package:
            package.write(lpk, "inner/haru.lpk")
        self.assertEqual(sources.open_source(self.root / "both.zip", self.temp).items[0].kind, "live2d")


@unittest.skipUnless(MODELS.is_dir() and anim.available("spine", family="4.2"), "needs a runtime and models")
class AnimationExportTest(unittest.IsolatedAsyncioTestCase):
    async def test_formats(self):
        model = await asyncio.to_thread(load_model, MODELS / "spine/4.2/spineboy/spineboy-pro.skel")
        player = model.player(width=100, height=80)
        player.set_animation("walk")
        ffmpeg = str(toolchain.find_ffmpeg() or "")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            for name in ("gif", "webp", "apng", "sheet", "png", "webm", "mp4", "mov"):
                if name in ("webm", "mp4", "mov") and video_encoder(ffmpeg, name) is None:
                    continue
                with self.subTest(name):
                    options = animation_render.ExportOptions(name, 100, 80, fps=10, end=0.5)
                    self.assertEqual(options.problem(), "")
                    parts = []
                    target = await animation_render.export(player, Path(folder, "out"), options, progress=parts.append)
                    if name == "sheet":
                        self.assertEqual(len(json.loads((target / "animation.json").read_text())["frames"]), 5)
                    elif name == "png":
                        self.assertEqual(len(list(target.iterdir())), 5)
                    else:
                        self.assertGreater(target.stat().st_size, 500)
                    if name in ("gif", "webp", "apng"):
                        with Image.open(target) as image:
                            self.assertEqual((image.n_frames, image.size), (5, (100, 80)))
                    self.assertTrue(parts)
            with self.assertRaises(InterruptedError):
                await animation_render.export(player, Path(folder, "no.gif"), options, cancelled=lambda: True)


@unittest.skipUnless((MODELS / "live2d/Haru/Haru.model3.json").exists() and anim.available("live2d"), "needs Live2D and Haru")
class Live2DExportTest(unittest.IsolatedAsyncioTestCase):
    async def test_first_frame_advances_both_motion_and_expression_clocks(self):
        player = EditorLive2D(MODELS / "live2d/Haru/Haru.model3.json", width=160, height=180, motion=None,
                              auto_blink=False, auto_breath=False, physics=False)
        for commands in ((("motion", "Idle", 0, True),), (("expression", "F05"),)):
            with self.subTest(commands=commands):
                async with player.session() as session:
                    await session.frame(0.8, *commands)
                    direct = await session.get_parameters()
                async with player.session() as session:
                    await session.frame(0, *commands)
                    await session.frame(0.8)
                    expected = await session.get_parameters()
                self.assertLess(max(abs(direct[k] - v) for k, v in expected.items()), 1e-5)

    async def test_trimmed_preview_matches_seek_with_or_without_manual_values(self):
        player = EditorLive2D(MODELS / "live2d/Haru/Haru.model3.json", width=191, height=253, motion=("Idle", 0),
                              expression="F05", auto_blink=False, auto_breath=False, physics=False, loop=True)
        player.set_parameter("ParamAngleX", 23.0)
        player.set_view(1.05, 0.02, -0.03)
        with tempfile.TemporaryDirectory() as folder:
            results = []
            for manual in (True, False):
                async with player.session() as session:
                    await session.frame(0)
                    look = [("view", 1.05, 0.02, -0.03), ("settle_expression",)]
                    if manual:
                        look.append(("parameter", "ParamAngleX", 23.0))
                    await session.frame(0, *look)
                    expected = (await session.frame(0, ("seek", 0.65))).image()
                self.assertIsNotNone(expected.getbbox())
                options = animation_render.ExportOptions("png", 191, 253, fps=12, start=0.65, end=0.9, include_manual=manual)
                preview = await animation_render.export(player, None, options, keep_view=True)
                self.assertEqual(preview.tobytes(), expected.tobytes())
                target = await animation_render.export(player, Path(folder, "sample"), options, keep_view=True)
                self.assertEqual(len(list(target.glob("*.png"))), 3)
                with Image.open(target / "frame_0001.png") as actual:
                    results.append(actual.tobytes())
                    self.assertEqual(results[-1], expected.tobytes())
            self.assertNotEqual(*results)


class BatchTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.clips = tuple(animation_batch.Clip(key, key, length)
                           for key, length in (("../test.1", .3), ("..:test.1", .7), ("長い" * 150, 1.0)))
        self.opts = animation_render.ExportOptions("apng", 20, 20, fps=10, start=.2)

    async def test_batch_uses_independent_clocks_and_never_reuses_a_folder(self):
        target = self.root / "batch"
        target.mkdir()
        parts = []

        async def render(clip, path, item, report):
            self.assertEqual((item.start, item.end), (0, clip.duration))
            path.write_bytes(b"output")
            report(1)
            return path

        path = await animation_batch.write_batch(target, self.clips, self.opts, render, progress=parts.append, cancelled=lambda: False)
        self.assertNotEqual(path, target)
        self.assertFalse(list(target.iterdir()))
        data = json.loads((path / "animations.json").read_text())
        self.assertEqual([entry["frames"] for entry in data["animations"]], [3, 7, 10])
        self.assertEqual(len(set(entry["path"].casefold() for entry in data["animations"])), 3)
        self.assertTrue(all((path / entry["path"]).parent == path and (path / entry["path"]).is_file()
                            for entry in data["animations"]))
        self.assertEqual(parts, sorted(parts))
        self.assertEqual(parts[-1], 1.0)
        self.assertAlmostEqual(parts[0], .99 * 3 / 20)

    async def test_batch_rolls_back_on_failure_cancellation_collision_and_bad_plan(self):
        target = self.root / "anim"
        seen = []

        async def render(clip, path, item, report):
            path.write_bytes(b"partial")
            seen.append(clip)
            if len(seen) == 2:
                raise RuntimeError("encoder")
            return path

        with self.assertRaisesRegex(RuntimeError, "encoder"):
            await animation_batch.write_batch(target, self.clips, self.opts, render, progress=lambda _: None, cancelled=lambda: False)
        self.assertFalse(list(self.root.iterdir()))
        seen.clear()
        with self.assertRaises(InterruptedError):
            await animation_batch.write_batch(target, self.clips, self.opts, render, progress=lambda _: None, cancelled=lambda: bool(seen))
        self.assertFalse(list(self.root.iterdir()))
        seen.clear()
        with self.assertRaises(ValueError):
            clips = (*self.clips, animation_batch.Clip("bad", "bad", 1e9))
            await animation_batch.write_batch(target, clips, self.opts, render, progress=lambda _: None, cancelled=lambda: False)
        self.assertFalse(seen)

        async def collide(*args):
            target.mkdir()
            return await render(*args)

        with self.assertRaises(FileExistsError):
            await animation_batch.write_batch(target, self.clips[:1], self.opts, collide, progress=lambda _: None, cancelled=lambda: False)
        self.assertEqual(list(self.root.iterdir()), [target])
        self.assertFalse(list(target.iterdir()))


class ExportLimitsTest(unittest.IsolatedAsyncioTestCase):
    def test_problems(self):
        from unittest.mock import patch

        make = animation_render.ExportOptions
        self.assertEqual(make(end=0).problem(), "range")
        self.assertEqual(make(start=-1).problem(), "range")
        self.assertEqual(make(end=float("nan")).problem(), "range")
        self.assertEqual(make(fps=0).problem(), "rate")
        self.assertEqual(make(fps=1e-310).problem(), "interval")
        self.assertEqual(make(fps=1, speed=61).problem(), "interval")
        self.assertEqual(make(width=99.5).problem(), "size")
        self.assertEqual(make(fps=101).problem(), "precision")
        self.assertEqual(make(format="webp", fps=1001).problem(), "precision")
        self.assertEqual(make("sheet", width=1024, sheet_size=1024).problem(), "grid")
        self.assertEqual(make("sheet", width=1024, sheet_size=1024, sheet_padding=0).problem(), "")
        self.assertEqual(make("sheet", sheet_columns=1024).problem(), "grid")
        self.assertEqual(make("apng", fps=1001).problem(), "precision")
        self.assertEqual(make(speed=float("inf")).problem(), "rate")
        self.assertEqual(make(end=1e200).problem(), "frames")
        self.assertEqual(make(speed=5e-324).problem(), "frames")
        self.assertEqual(make(fps=30, speed=2).frames, 15)
        with self.assertRaisesRegex(ValueError, "frames"):
            make(end=1e200).timeline()
        self.assertEqual(make(width=5000).problem(), "size")
        self.assertEqual(make(end=3000).problem(), "frames")
        for fmt in ("gif", "webp", "apng"):
            self.assertEqual(make(fmt, end=60, width=2048, height=2048).problem(), "")
            with patch("app.core.animation_render.edition.in_browser", return_value=True):
                self.assertEqual(make(fmt, end=60, width=2048, height=2048).problem(), "memory")
        self.assertEqual(make("png", 2048, 2048, end=60).problem(), "")
        self.assertEqual(make("pose", start=3, end=0).timeline(), [3])
        self.assertEqual(make("pose", start=3, end=0).timeline(duration=3), [3])
        self.assertEqual(make(start=2, end=3).problem(duration=2), "start")
        self.assertEqual(make(start=1, end=3).problem(duration=2), "")
        with self.assertRaisesRegex(ValueError, "start"):
            make(start=4, end=5).timeline(duration=2)
        self.assertEqual(make("pose", start=float("nan")).problem(), "range")
        self.assertEqual(make("unknown").problem(), "format")

    async def test_partial_frames_fit_the_selected_range_and_encoded_clock(self):
        async def draw(times):
            for index in range(len(times)):
                frame = Image.new("RGBA", (32, 32))
                frame.paste((10, 135, 159, 255), (index, 2, index + 12, 18))
                yield frame

        for fmt, end, speed, frames, duration in (("gif", 0.39, 1, 10, 390), ("webp", 0.39, 1, 10, 390),
                                                  ("webp", 0.075, 1, 2, 75), ("gif", 0.075, 1, 2, 80),
                                                  ("apng", 0.075, 1, 2, 75), ("apng", 0.195, 0.5, 10, 390),
                                                  ("gif", 0.195, 0.5, 10, 390)):
            with self.subTest(fmt=fmt, end=end, speed=speed), tempfile.TemporaryDirectory() as folder:
                options = animation_render.ExportOptions(fmt, 32, 32, fps=25, start=0.65, end=0.65 + end,
                                                         speed=speed, lossless_webp=True)
                times = options.timeline()
                self.assertEqual(len(times), frames)
                self.assertAlmostEqual(times[-1], 0.65 + end - end / frames)
                self.assertAlmostEqual(options.output_seconds, duration / 1000)
                target = await animation_render._write(draw(times), Path(folder, "clip"), options, lambda _: None, lambda: False)
                with Image.open(target) as image:
                    self.assertEqual(image.n_frames, frames)
                    elapsed = 0
                    for index in range(frames):
                        image.seek(index)
                        image.load()
                        elapsed += image.info["duration"]
                    self.assertEqual(elapsed, duration)

    def test_fixed_rate_rounds_to_the_closest_frame_and_keeps_the_grid(self):
        for fmt in ("png", "mp4", "webm", "mov"):
            options = animation_render.ExportOptions(fmt, 32, 32, fps=25, start=1, end=1.39)
            self.assertEqual(options.frames, 10)
            self.assertAlmostEqual(options.output_seconds, 0.4)
            self.assertAlmostEqual(options.frame_interval, 0.04)
            if fmt == "png":
                self.assertEqual(options.timeline()[-1], 1 + 9 / 25)
        self.assertEqual(animation_render.ExportOptions("gif", end=140, fps=1 / 60).problem(), "interval")

    def test_short_preview_preserves_framing_and_caps_duration_and_pixels(self):
        make = animation_render.ExportOptions
        self.assertIsNone(make("pose").sample_clip())
        self.assertIsNone(make("webp", end=0.01).sample_clip())
        for width, height in ((4096, 4096), (2048, 1200), (700, 2100), (4096, 16)):
            options = make("png", width, height, start=0.5, end=6, speed=0.5, fps=60, include_manual=False)
            clip = options.sample_clip()
            self.assertEqual((clip.start, clip.end, clip.frames, clip.output_seconds), (0.5, 2.5, 60, 4.0))
            self.assertLessEqual(clip.frames * clip.width * clip.height * 4, 25 * 1024**2)
            self.assertAlmostEqual(clip.width / clip.height, width / height, delta=0.01)
            self.assertFalse(clip.include_manual)
            self.assertEqual((options.width, options.height, options.fps, options.end), (width, height, 60, 6))
        short = make("webp", 1024, 512, start=1.25, end=1.445, speed=0.5, fps=15).sample_clip()
        self.assertEqual((short.width, short.height, short.frames), (640, 320, 6))
        self.assertAlmostEqual(short.output_seconds, 0.39)

    async def test_motion_preview_is_in_memory_and_closes_when_interrupted(self):
        ended = asyncio.Event()

        async def draw():
            try:
                for i in range(4):
                    yield Image.new("RGBA", (21, 25), (10, i, 0, 42))
            finally:
                ended.set()

        options = animation_render.ExportOptions("mp4", 21, 25, fps=4)
        frames = []
        first = await animation_render._write(draw(), None, options, lambda _: None, lambda: False, frames.append)
        self.assertIs(first, frames[0])
        self.assertTrue(ended.is_set())
        self.assertEqual([frame.size for frame in frames], [(22, 26)] * 4)
        self.assertTrue(all(frame.getpixel((21, 25)) == (255, 255, 255) for frame in frames))
        ended.clear()
        frames.clear()
        with self.assertRaises(InterruptedError):
            await animation_render._write(draw(), None, options, lambda _: None, lambda: len(frames) >= 2, frames.append)
        self.assertEqual(len(frames), 2)
        self.assertTrue(ended.is_set())

    async def test_stream_writes_before_drawing_the_next_frame_and_cleans_up(self):
        options = animation_render.ExportOptions("png", 32, 32, fps=2)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "frames"
            target.mkdir()
            (target / "old").write_bytes(b"keep")
            progress = []

            async def draw():
                yield Image.new("RGBA", (32, 32))
                self.assertTrue(list(root.glob(".fuwamado-*/frames/frame_0001.png")))
                self.assertFalse((root / "frames 2").exists())
                raise RuntimeError("render failed")

            with self.assertRaisesRegex(RuntimeError, "render failed"):
                await animation_render._write(draw(), target, options, progress.append, lambda: False)
            self.assertEqual(len(progress), 1)
            self.assertEqual(list(root.iterdir()), [target])
            self.assertEqual((target / "old").read_bytes(), b"keep")

    async def test_trimming_keeps_soft_edges_and_protects_a_previous_pose_when_empty(self):
        options = animation_render.ExportOptions("pose", 32, 32, trim_pose=True)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, "pose.png")
            canvas = Image.new("RGBA", (32, 32), (255, 1, 1, 0))
            canvas.paste((12, 34, 56, 200), (3, 4, 23, 27))
            canvas.putpixel((2, 5), (1, 2, 3, 1))

            async def draw(frame):
                yield frame

            preview = await animation_render._write(draw(canvas), None, options, lambda _: None, lambda: False)
            self.assertFalse(target.exists())
            await animation_render._write(draw(canvas), target, options, lambda _: None, lambda: False)
            with Image.open(target) as image:
                self.assertEqual(image.size, (21, 23))
                self.assertEqual(image.getpixel((0, 1)), (1, 2, 3, 1))
                self.assertEqual(image.tobytes(), preview.tobytes())
            original = target.read_bytes()
            with self.assertRaises(animation_render.EmptyPoseError):
                await animation_render._write(draw(Image.new("RGBA", (32, 32))), target, options, lambda _: None, lambda: False)
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(list(target.parent.iterdir()), [target])

    async def test_output_preview_releases_the_renderer_after_a_single_frame_and_applies_format_rules(self):
        closed = []

        async def draw():
            try:
                frame = Image.new("RGBA", (21, 25))
                frame.putpixel((0, 0), (10, 100, 200, 57))
                yield frame
                self.fail("Preview rendered a second output frame")
            finally:
                closed.append(True)

        formats = ("mp4", "webm", "mov", "gif", "webp", "png", "apng", "sheet", "pose")
        for fmt in formats:
            options = animation_render.ExportOptions(fmt, 21, 25)
            image = await animation_render._write(draw(), None, options, lambda _: None, lambda: False)
            self.assertEqual(image.size, (22, 26) if fmt in ("mp4", "webm") else (21, 25))
            self.assertEqual(image.convert("RGBA").getpixel((0, 0))[3],
                             0 if fmt == "gif" else 255 if fmt == "mp4" else 57)
            self.assertEqual(image.convert("RGBA").getpixel((image.width - 1, image.height - 1))[3],
                             255 if fmt == "mp4" else 0)
        self.assertEqual(len(closed), len(formats))

    async def test_task_cancellation_during_encoding_never_replaces_old_files(self):
        from unittest.mock import patch

        async def draw():
            yield Image.new("RGBA", (32, 32), (1, 2, 3, 40))

        save = Image.Image.save
        for fmt, ext in (("pose", "png"), ("webp", "webp"), ("gif", "gif"), ("apng", "apng")):
            with self.subTest(fmt), tempfile.TemporaryDirectory() as folder:
                target = Path(folder, "saved." + ext)
                target.write_bytes(b"previous")
                wrote, finish = threading.Event(), threading.Event()
                parts = []

                def delayed(image, *args, wrote=wrote, finish=finish, **kwargs):
                    save(image, *args, **kwargs)
                    wrote.set()
                    self.assertTrue(finish.wait(5))

                with patch.object(Image.Image, "save", delayed):
                    options = animation_render.ExportOptions(fmt, 32, 32, fps=1)
                    task = asyncio.create_task(animation_render._write(draw(), target, options, parts.append, lambda: False))
                    try:
                        self.assertTrue(await asyncio.to_thread(wrote.wait, 5))
                        task.cancel()
                        await asyncio.sleep(0)
                    finally:
                        finish.set()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                self.assertNotIn(1, parts)
                self.assertEqual(target.read_bytes(), b"previous")
                self.assertEqual(list(target.parent.iterdir()), [target])

    async def test_cancel_after_writing_last_frame_keeps_existing_pose(self):
        options = animation_render.ExportOptions("pose", 32, 32)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, "frame.png")
            target.write_bytes(b"keep")
            parts = []

            async def draw():
                yield Image.new("RGBA", (32, 32))

            with self.assertRaises(InterruptedError):
                await animation_render._write(draw(), target, options, parts.append, lambda: bool(parts))
            self.assertEqual(target.read_bytes(), b"keep")
            self.assertEqual(list(target.parent.iterdir()), [target])

    async def test_cannot_overwrite_a_live2d_texture_from_the_editor_or_an_edited_preview(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            texture = root / "texture.png"
            texture.write_bytes(b"original")
            model = root / "model.model3.json"
            model.write_text(json.dumps({"FileReferences": {"Textures": ["texture.png"]}}))
            original = anim.Live2D(model)
            edited = anim.Live2D(root / "copy" / model.name)
            with self.assertRaises(animation_render.SourceFileError):
                await animation_render.protect_source(original, texture.with_suffix(""), "pose")
            with self.assertRaises(animation_render.SourceFileError):
                await animation_render.protect_source(edited, texture, "pose", origin=str(model))
            self.assertEqual(texture.read_bytes(), b"original")

    async def test_exact_pose_commands_do_not_advance_by_an_extra_frame(self):
        from unittest.mock import AsyncMock, MagicMock

        copy = MagicMock()
        session = copy.session.return_value.__aenter__.return_value
        frame = MagicMock(events=[])
        frame.image.return_value = Image.new("RGBA", (32, 32))
        session.frame = AsyncMock(return_value=frame)
        with tempfile.TemporaryDirectory() as folder:
            options = animation_render.ExportOptions("png", 32, 32, start=0.25, end=1, fps=4)
            await animation_render.export_poses(copy, Path(folder, "out"), options, lambda t: [("seek", t)])
            self.assertEqual([call.args for call in session.frame.await_args_list][1:],
                             [(0, ("seek", t)) for t in (0.25, 0.5, 0.75)])

    async def test_late_render_error_stops_export(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock

        copy = MagicMock()
        session = copy.session.return_value.__aenter__.return_value
        good = MagicMock(events=[])
        good.image.return_value = Image.new("RGBA", (512, 512))
        bad = SimpleNamespace(events=[("error", "lost renderer")])
        session.frame = AsyncMock(side_effect=[good, good, good, bad])
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, "out.gif")
            with self.assertRaisesRegex(RuntimeError, "lost renderer"):
                await animation_render.export_poses(copy, target, animation_render.ExportOptions(), lambda t: [])
            self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
