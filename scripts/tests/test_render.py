"""Render the Lumi sample with the real Spine runtime, off screen."""
import tempfile
import unittest
from pathlib import Path

from isolation import isolate

isolate()

import flet_anim as anim
from PIL import Image

from app.core import scanner, thumbnails
from app.core.library import Library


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


if __name__ == "__main__":
    unittest.main()
