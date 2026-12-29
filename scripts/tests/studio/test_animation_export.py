from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app.studio.animation_export import (
    estimated_memory, frame_duration_ms, frame_times, output_path, write_animation,
)
from app.studio.frame_packages import SheetGrid


def _frames(count=4, size=(12, 8)):
    frames = []
    for index in range(count):
        image = Image.new("RGBA", size, (0, 0, 0, 0))
        image.paste((200, 40 * index, 10, 255), (index, 0, index + 4, 4))
        image.putpixel((size[0] - 1, size[1] - 1), (0, 0, 255, 60))  # a soft edge
        frames.append(image)
    return frames


class AnimationExportTests(unittest.TestCase):
    def test_frame_times_exclude_the_seam_and_follow_speed(self):
        self.assertEqual(frame_times(0, 1, 4), [0, 0.25, 0.5, 0.75])
        self.assertEqual(frame_times(1, 2, 4, speed=2), [1, 1.5])
        self.assertEqual(frame_times(0, 0, 30), [0])  # a still pose is one frame
        with self.assertRaises(ValueError):
            frame_times(0, 1, 0)
        self.assertEqual(frame_duration_ms(30), 33)
        self.assertEqual(estimated_memory(10, 100, 50), 200_000)

    def test_output_path_adds_the_format_suffix(self):
        self.assertEqual(output_path("a/run", "gif"), Path("a/run.gif"))
        self.assertEqual(output_path("a/run.GIF", "gif"), Path("a/run.GIF"))
        self.assertEqual(output_path("a/run.png", "png"), Path("a/run"))

    def test_gif_webp_and_png_sequence_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            seen = []
            gif = write_animation(_frames(), root / "out", "gif", 10, transparent=True, progress=seen.append)
            self.assertEqual(seen, [0, 1, 2, 3])
            with Image.open(gif) as image:
                self.assertEqual((image.n_frames, image.size, image.info.get("duration")), (4, (12, 8), 100))
                self.assertEqual(image.info.get("transparency"), 255)
                self.assertEqual(image.convert("RGBA").getpixel((11, 0))[3], 0)  # clear stays clear
            opaque = write_animation(_frames(), root / "solid.gif", "gif", 10, transparent=False,
                                     background=(255, 255, 255))
            with Image.open(opaque) as image:
                self.assertEqual(image.convert("RGB").getpixel((11, 0)), (255, 255, 255))
            webp = write_animation(_frames(), root / "out", "webp", 10, transparent=True)
            with Image.open(webp) as image:
                self.assertEqual((image.n_frames, image.mode), (4, "RGBA"))
                self.assertEqual(image.getpixel((11, 0))[3], 0)
            folder = write_animation(_frames(), root / "seq", "png", 10, transparent=True)
            files = sorted(folder.glob("*.png"))
            self.assertEqual([path.name for path in files][:2], ["frame_0001.png", "frame_0002.png"])
            with Image.open(files[0]) as image:
                self.assertEqual(image.getpixel((11, 7)), (0, 0, 255, 60))  # soft alpha kept

    def test_mov_preserves_odd_sides_and_all_alpha_levels(self):
        import shutil
        import subprocess
        from app.studio.animation_export import video_encoder

        ffmpeg = shutil.which("ffmpeg")
        probe = shutil.which("ffprobe")
        if not probe or not video_encoder(ffmpeg, "mov"):
            self.skipTest("Needs prores_ks and ffprobe")
        with tempfile.TemporaryDirectory() as directory:
            size = (257, 45)
            image = Image.new("RGBA", size, (212, 63, 39, 255))
            image.putalpha(Image.frombytes("L", size, bytes([*range(256), 255]) * 45))
            for transparent in (True, False):
                path = write_animation([image, image], Path(directory) / "interchange", "mov", 24,
                                       transparent=transparent, background=(50, 100, 210), ffmpeg=ffmpeg)
                self.assertEqual(path.suffix, ".mov")
                info = json.loads(subprocess.check_output([probe, "-v", "error", "-show_streams", "-of", "json", str(path)]))["streams"][0]
                self.assertEqual((info["codec_tag_string"], info["profile"], info["nb_frames"]), ("ap4h", "4444", "2"))
                self.assertEqual((info["width"], info["height"]), size)
                raw = subprocess.check_output([ffmpeg, "-v", "error", "-i", str(path), "-frames:v", "1",
                                               "-f", "rawvideo", "-pix_fmt", "rgba", "-"])
                decoded = Image.frombytes("RGBA", size, raw)
                for i in range(256):
                    alpha = decoded.getpixel((i, 10))[-1]
                    self.assertLessEqual(abs(alpha - (i if transparent else 255)), 1)
                for x in (0, 128, 255):
                    expected = (212, 63, 39) if transparent else tuple(round(a * x / 255 + b * (1 - x / 255))
                                      for a, b in zip((212, 63, 39), (50, 100, 210), strict=True))
                    for a, b in zip(expected, decoded.getpixel((x, 10))[:3], strict=True):
                        self.assertLessEqual(abs(a - b), 5)

    def test_video_needs_ffmpeg_and_encodes_webm_with_alpha_and_mp4(self):
        import shutil
        import subprocess
        from app.studio.animation_export import video_encoder
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(RuntimeError):
                write_animation(_frames(), Path(directory) / "x", "mp4", 10, ffmpeg=None)
        self.assertIsNone(video_encoder(None, "webm"))
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or video_encoder(ffmpeg, "webm") is None or video_encoder(ffmpeg, "mp4") is None:
            self.skipTest("ffmpeg with WebM and MP4 encoders is not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            frames = _frames(size=(13, 9))  # odd sizes are padded for 4:2:0
            webm = write_animation(frames, root / "a", "webm", 10, transparent=True, ffmpeg=ffmpeg)
            mp4 = write_animation(frames, root / "a", "mp4", 10, transparent=True, ffmpeg=ffmpeg)
            self.assertEqual((webm.name, mp4.name), ("a.webm", "a.mp4"))
            png = root / "first.png"
            subprocess.run([ffmpeg, "-v", "error", "-y", "-c:v", video_encoder(ffmpeg, "webm")[0], "-i", str(webm),
                            "-frames:v", "1", str(png)], check=True)
            with Image.open(png) as image:
                self.assertEqual(image.size, (14, 10))
                self.assertEqual(image.convert("RGBA").getpixel((11, 0))[3], 0)  # alpha survives in WebM

    def test_webp_keeps_the_transparent_canvas_around_a_still_pose(self):
        with tempfile.TemporaryDirectory() as folder:
            frame = Image.new("RGBA", (32, 32))
            frame.paste((32, 180, 190, 255), (4, 4, 25, 25))
            target = write_animation([frame] * 3, Path(folder) / "out", "webp", 25)
            with Image.open(target) as image:
                self.assertEqual(image.mode, "RGBA")
                self.assertEqual(image.getpixel((0, 0))[3], 0)
                self.assertEqual(image.getpixel((12, 12))[3], 255)

    def test_lossless_webp_preserves_colors_including_soft_edges(self):
        with tempfile.TemporaryDirectory() as folder:
            frames = _frames()
            target = write_animation(frames, Path(folder) / "out", "webp", 25, lossless=True)
            with Image.open(target) as image:
                self.assertEqual(image.n_frames, len(frames))
                for i, frame in enumerate(frames):
                    image.seek(i)
                    self.assertEqual(image.convert("RGBA").tobytes(), frame.tobytes())

    def test_animated_still_streams_preserve_frame_order_and_loop_policy(self):
        import weakref

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for fmt in ("gif", "webp", "apng"):
                for plays in (0, 1, 3):
                    with self.subTest(fmt=fmt, plays=plays):
                        refs = []

                        def frames():
                            for x in (1, 1, 4, 9, 11, 0, 0, 5):
                                image = Image.new("RGBA", (31, 27))
                                if x:
                                    image.paste((16, 21, 255, 255), (x, 7, x + 4, 10))
                                image.putpixel((28, 25), (222, 113, 84, 65))
                                refs.append(weakref.ref(image))
                                yield image
                                self.assertLessEqual(sum(r() is not None for r in refs), 3)

                        path = write_animation(frames(), root / "out", fmt, 30, lossless=True, plays=plays,
                                               gif_threshold=64, gif_colors=16)
                        if fmt == "apng":
                            self.assertTrue(path.read_bytes().endswith(b"\0\0\0\0IEND\xaeB\x60\x82"))
                        with Image.open(path) as out:
                            expected = (None if plays == 1 else max(0, plays - 1)) if fmt == "gif" else plays
                            self.assertEqual(out.info.get("loop"), expected)
                            self.assertEqual(out.n_frames, 8)
                            duration = 0.
                            for index, x in enumerate((1, 1, 4, 9, 11, 0, 0, 5)):
                                out.seek(index)
                                image = out.convert("RGBA")
                                duration += out.info["duration"]
                                self.assertEqual(image.getpixel((28, 25))[3], 255 if fmt == "gif" else 65)
                                self.assertEqual([i for i in range(image.width) if image.getpixel((i, 8))[3]],
                                                 list(range(x, x + 4)) if x else [])
                            self.assertEqual(duration, 270 if fmt == "gif" else 267)

    def test_webp_reused_canvas_and_odd_movement(self):
        canvas = Image.new("RGBA", (67, 51))
        expected = []

        def frames():
            for x, alpha in ((3, 99), (6, 99), (6, 255), (9, 112), (12, 92), (3, 99)):
                canvas.paste((0, 0, 0, 0), (0, 0, 67, 51))
                canvas.paste((33, 86, 155, alpha), (x, x + 2, x + 14, x + 5))
                expected.append(canvas.tobytes())
                yield canvas

        with tempfile.TemporaryDirectory() as folder:
            target = write_animation(frames(), Path(folder) / "canvas", "webp", 60, lossless=True)
            with Image.open(target) as movie:
                self.assertEqual(movie.n_frames, len(expected))
                for n, data in enumerate(expected):
                    movie.seek(n)
                    self.assertEqual(movie.convert("RGBA").tobytes(), data)

    def test_raster_stream_errors_do_not_truncate(self):
        with tempfile.TemporaryDirectory() as folder:
            for fmt in ("gif", "webp", "apng"):
                dest = Path(folder) / ("art." + fmt)
                dest.write_bytes(b"previous")
                progress = []
                with self.assertRaises(InterruptedError):
                    write_animation(_frames(), dest, fmt, 20, cancelled=lambda: len(progress) == 2, progress=progress.append)
                with self.assertRaises(ValueError):
                    write_animation([*_frames(), Image.new("RGB", (15, 15))], dest, fmt, 20)
                self.assertEqual(dest.read_bytes(), b"previous")
            for fmt, options in [("gif", {"gif_colors": 0}), ("webp", {"quality": -5}), ("apng", {"plays": 100000})]:
                with self.assertRaises(ValueError):
                    write_animation(_frames(), Path(folder) / "other", fmt, 20, **options)

    def test_gif_timestamps_do_not_drift(self):
        with tempfile.TemporaryDirectory() as folder:
            gif = write_animation(_frames(5) * 6, Path(folder) / "out", "gif", 30)
            with Image.open(gif) as image:
                durations = []
                for i in range(image.n_frames):
                    image.seek(i)
                    durations.append(image.info["duration"])
                self.assertEqual(sum(durations), 1000)

    def test_png_sequence_does_not_mix_with_existing_or_partial_frames(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = write_animation(_frames(), root / "seq", "png", 25)
            seen = []
            with self.assertRaises(InterruptedError):
                write_animation(_frames(), target, "png", 25, progress=seen.append, cancelled=lambda: bool(seen))
            self.assertEqual(list(root.iterdir()), [target])
            replacement = write_animation(_frames(2), target, "png", 25)
            self.assertNotEqual(target, replacement)
            self.assertEqual(len(list(target.iterdir())), 4)
            self.assertEqual(len(list(replacement.iterdir())), 2)

    def test_apng_preserves_duplicates_and_reset_to_transparency(self):
        frames = _frames() + _frames(1) * 2
        with tempfile.TemporaryDirectory() as folder:
            for transparent in (True, False):
                path = write_animation(iter(frames), Path(folder, "movie"), "apng", 29.97, transparent=transparent)
                with Image.open(path) as movie:
                    self.assertEqual((movie.n_frames, movie.info["loop"]), (len(frames), 0))
                    duration = 0
                    for i, expected in enumerate(frames):
                        movie.seek(i)
                        movie.load()
                        duration += movie.info["duration"]
                        if transparent:
                            self.assertEqual(movie.convert("RGBA").tobytes(), expected.tobytes())
                        else:
                            self.assertEqual(movie.convert("RGB").getpixel((0, 6)), (255, 255, 255))
                    self.assertEqual(duration, round(1000 * len(frames) / 29.97))

    def test_sheet_layout_registration_gutters_and_durations_across_pages(self):
        frames = _frames(8, size=(13, 11))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            grid = SheetGrid((13, 11), limit=32, padding=1, columns=1)
            path = write_animation(frames, root / "dance.v1", "sheet", 24, grid=grid)
            self.assertEqual(path, root / "dance.v1")
            data = json.loads((path / "animation.json").read_text())
            self.assertEqual(len(data["pages"]), 4)
            self.assertEqual(sum(f["duration"] for f in data["frames"]), 333)
            self.assertEqual(len(data["frames"]), len(frames))
            for source, item in zip(frames, data["frames"], strict=True):
                page = data["pages"][item["page"]]
                details = json.loads((path / page["data"]).read_text())
                self.assertEqual(details["frames"][item["name"]]["frame"], item["frame"])
                with Image.open(path / page["image"]) as atlas:
                    self.assertLessEqual(max(atlas.size), 32)
                    x, y = item["frame"]["x"], item["frame"]["y"]
                    self.assertEqual(atlas.crop((x, y, x + 13, y + 11)).tobytes(), source.tobytes())
                    self.assertEqual(atlas.getpixel((x + 13, y + 11)), source.getpixel((12, 10)))

    def test_streamed_package_cancellation_and_malformed_frames_leave_old_result(self):
        for fmt in ("apng", "sheet"):
            with self.subTest(fmt), tempfile.TemporaryDirectory() as folder:
                target = Path(folder) / "test"
                grid = SheetGrid((12, 8), limit=24)
                first = write_animation(_frames(), target, fmt, 30, grid=grid)
                seen = []
                with self.assertRaises(InterruptedError):
                    write_animation(_frames(), target, fmt, 30, grid=grid, progress=seen.append, cancelled=lambda: len(seen) >= 2)
                with self.assertRaises(ValueError):
                    write_animation([*_frames(1), Image.new("RGBA", (13, 8))], target, fmt, 30, grid=grid)
                self.assertEqual(list(Path(folder).iterdir()), [first])
                if fmt == "sheet":
                    self.assertNotEqual(write_animation(_frames(), target, fmt, 30, grid=grid), first)
                else:
                    with Image.open(first) as movie:
                        self.assertEqual(movie.n_frames, 4)

    def test_encoder_failure_keeps_old_file(self):
        from unittest.mock import patch

        def fail(frames, target, *args, **kwargs):
            target.write_bytes(b"incomplete")
            raise RuntimeError("encoder failed")

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "saved.mp4"
            target.write_bytes(b"original")
            with patch("app.studio.animation_export._write_video", side_effect=fail):
                with self.assertRaisesRegex(RuntimeError, "encoder failed"):
                    write_animation(_frames(), target, "mp4", 10)
            self.assertEqual(target.read_bytes(), b"original")
            self.assertEqual(list(root.iterdir()), [target])

    def test_cancel_writes_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "out.webp"
            with self.assertRaises(InterruptedError):
                write_animation(_frames(), target, "webp", 10, cancelled=lambda: True)
            self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
