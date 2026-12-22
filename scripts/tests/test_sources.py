"""Opening pictures, folders, packages and archives, and writing animations."""
from __future__ import annotations

import asyncio
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from packages import write_lpk
from PIL import Image

from app.core import animation_render, sources
from app.core.loading import load_model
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
            for name in ("gif", "webp", "png", "webm", "mp4"):
                if name in ("webm", "mp4") and video_encoder(ffmpeg, name) is None:
                    continue
                with self.subTest(name):
                    options = animation_render.ExportOptions(name, 100, 80, fps=10, end=0.5)
                    self.assertEqual(options.problem(), "")
                    parts = []
                    target = await animation_render.export(player, Path(folder, "out"), options, progress=parts.append)
                    if name == "png":
                        self.assertEqual(len(list(target.iterdir())), 5)
                    else:
                        self.assertGreater(target.stat().st_size, 500)
                    if name in ("gif", "webp"):
                        with Image.open(target) as image:
                            self.assertEqual((image.n_frames, image.size), (5, (100, 80)))
                    self.assertTrue(parts)
            with self.assertRaises(InterruptedError):
                await animation_render.export(player, Path(folder, "no.gif"), options, cancelled=lambda: True)

    def test_problems(self):
        make = animation_render.ExportOptions
        self.assertEqual(make(end=0).problem(), "range")
        self.assertEqual(make(width=5000).problem(), "size")
        self.assertEqual(make(end=3000).problem(), "frames")
        self.assertEqual(make(end=60, width=2048, height=2048).problem(), "memory")


if __name__ == "__main__":
    unittest.main()
