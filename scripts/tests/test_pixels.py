"""Exact output sampling is independent of both preview scaling and inspection backdrop."""
import io
import unittest
from types import SimpleNamespace

from isolation import isolate

isolate()

from PIL import Image
from render_checks import assert_render

from app.presentation.pixels import Lens
from app.ui.components.pixel_inspector import Plate


class PixelTests(unittest.TestCase):
    def test_render_rounding_checks_local_and_global_color_and_alpha(self):
        base = Image.new("RGBA", (64, 64), (32, 50, 80, 255))
        rounded = base.copy()
        rounded.putpixel((10, 10), (31, 52, 80, 254))
        assert_render(self, base, rounded)
        with self.assertRaises(AssertionError):
            assert_render(self, base, rounded, changed=True)

        tint = Image.new("RGBA", base.size, (33, 50, 80, 255))
        edge = base.copy()
        edge.putpixel((10, 10), (32, 50, 80, 245))
        dot = base.copy()
        dot.putpixel((10, 10), (40, 50, 80, 255))
        for other in (tint, edge, dot):
            with self.assertRaises(AssertionError):
                assert_render(self, base, other)
            assert_render(self, base, other, changed=True)

    def test_coordinates_at_every_zoom_and_edge(self):
        for size in ((1, 1), (4096, 1), (3, 4096), (1280, 720), (57, 39)):
            for zoom in (1, 2, 4, 8, 16, 32):
                view = Lens(0, 0, zoom)
                for x in (0, size[0] // 2, size[0] - 1):
                    for y in (0, size[1] // 2, size[1] - 1):
                        tile = view.at(size, x, y).tile(size, (292, 128))
                        self.assertEqual(tile.locate(*tile.pointer(x, y)), (x, y))
                        self.assertTrue(0 <= tile.left <= x < tile.right <= size[0])
                        self.assertTrue(0 <= tile.top <= y < tile.bottom <= size[1])
                        self.assertLessEqual(tile.size[0], 292)
                        self.assertLessEqual(tile.size[1], 128)
                        self.assertEqual(tile.locate(-1., -10.), (tile.left, tile.top))
                        self.assertEqual(tile.locate(*tile.size), (tile.right - 1, tile.bottom - 1))

    def test_letterbox_mapping_and_fractional_drags(self):
        size = (2048, 512)
        pose = SimpleNamespace(scale=2., translation_x=-384., translation_y=-100.)
        view = Lens.from_view(size, (512, 200), pose)
        self.assertEqual(view.pixel, (1280, 256))
        for _ in range(8):
            view = view.drag(size, 1, -.5)
        self.assertEqual(view.pixel, (1278, 257))
        self.assertEqual(view.magnify(-8).zoom, 1)
        self.assertEqual(view.magnify(8).zoom, 32)
        self.assertEqual(view.drag(size, 9000, -9000).pixel, (0, 511))

    def test_readout_uses_full_size_original_even_for_a_one_pixel_slice(self):
        for size in ((2048, 1), (1, 4096), (1519, 321)):
            im = Image.new("RGBA", size)
            xy = size[0] - 1, size[1] - 1
            im.putpixel(xy, (255, 0, 1, 128))
            plate = Plate.prepare(im, 100)
            self.assertEqual(max(Image.open(io.BytesIO(plate.overview)).size), 100)
            self.assertEqual(plate.image.size, size)
            box = (*xy, *size)
            for channel, expected in (("color", (255, 0, 1, 128)), ("alpha", 128), ("white", (255, 127, 128, 255)),
                                      ("black", (128, 0, 1, 255))):
                with Image.open(io.BytesIO(plate.png(box, channel))) as patch:
                    self.assertEqual(patch.getpixel((0, 0)), expected)
            self.assertEqual(im.getpixel(xy), (255, 0, 1, 128))

    def test_indexed_palette_retains_one_bit_transparency(self):
        original = Image.new("P", (4, 4), 0)
        original.putpalette([127, 50, 35, 40, 65, 80])
        original.info["transparency"] = 0
        original.putpixel((1, 0), 1)
        plate = Plate.prepare(original, 12)
        self.assertEqual(plate.image.getpixel((0, 0)), (127, 50, 35, 0))
        self.assertEqual(plate.image.getpixel((1, 0)), (40, 65, 80, 255))
        self.assertEqual(original.mode, "P")
