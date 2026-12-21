"""Render the Lumi sample with the real Spine runtime, off screen."""
import asyncio
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from PIL import Image

from app.core import scanner, thumbnails
from app.core.library import Library
from app.core.loading import load_model, old_family
from app.studio.spine_converter import convert_spine


def sample() -> Path | None:
    try:
        return anim.sample("spine")
    except FileNotFoundError:
        return None


@unittest.skipUnless(sample(), "run `pixi run samples` first")
@unittest.skipUnless(anim.available("spine", family="4.2"), "run `pixi run native 4.2` first")
class SpineTest(unittest.IsolatedAsyncioTestCase):
    async def test_scan_and_thumbnail(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = Library(":memory:")
            self.addCleanup(library.close)
            library.add_folder(sample().parent)
            library.apply_scan(scanner.scan(sample().parent))
            (entry,) = library.entries()
            self.assertEqual((entry.kind, entry.name), ("spine", "lumi"))
            target = thumbnails.cache_file(Path(tmp), entry)
            await thumbnails.render(entry, target)
            with Image.open(target) as image:
                self.assertEqual(image.size, (thumbnails.WIDTH, thumbnails.HEIGHT))
                self.assertIsNotNone(image.getchannel("A").getbbox(), "the picture is empty")

MODELS = ROOT / ".models"


@unittest.skipUnless(MODELS.is_dir(), "run `pixi run models` first")
class PublicModelsTest(unittest.IsolatedAsyncioTestCase):
    """The official samples: every Spine version and Live2D."""

    async def draw(self, path):
        frame = await (await asyncio.to_thread(load_model, path)).preview(width=200, height=200, timeout=40)
        self.assertTrue(any(frame.pixels), f"{path} is empty")

    async def test_spine(self):
        for path in sorted(MODELS.glob("spine/*/*/*-pro.*")):
            if path.suffix in (".json", ".skel") and anim.available("spine", family=path.parts[-3]):
                with self.subTest(path=str(path.relative_to(MODELS))):
                    await self.draw(path)

    async def test_old_spine_is_shown_converted(self):
        source = MODELS / "spine/3.8/spineboy/spineboy-pro.json"
        with tempfile.TemporaryDirectory() as tmp:
            for version in ("3.5.51", "3.6.53", "3.7.94"):
                with self.subTest(version=version):
                    old = await asyncio.to_thread(convert_spine, source, tmp, version, "skel")
                    self.assertEqual(old_family(old.skeleton_path), version[:3])
                    await self.draw(old.skeleton_path)
        self.assertEqual(old_family(source), "")

    @unittest.skipUnless(anim.available("live2d"), "the Live2D runtime is not installed")
    async def test_live2d(self):
        for path in sorted(MODELS.glob("live2d/*/*.model3.json")):
            with self.subTest(path=path.name):
                await self.draw(path)


if __name__ == "__main__":
    unittest.main()
