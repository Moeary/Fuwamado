"""Previous/next sampling, opacity, frame cache reuse and cancellation."""
import unittest
from types import SimpleNamespace

from isolation import isolate

isolate()

from PIL import Image

from app.presentation.onion import Neighbor, neighbors, paint
from app.ui.stores.onion import Onion


class OnionTest(unittest.IsolatedAsyncioTestCase):
    def test_boundaries_and_irregular_key_spacing(self):
        marks = neighbors(.2, .4, 30, earlier=3, later=3, stride=3)
        self.assertEqual(marks, (Neighbor(0., -2), Neighbor(.1, -1), Neighbor(.3, 1), Neighbor(.4, 2)))
        self.assertEqual(neighbors(.25, .5, 30, earlier=2, later=1, keys=[0, .17, .05, .17, .250001, .3, .8]),
                         (Neighbor(.05, -2), Neighbor(.17, -1), Neighbor(.3, 1)))
        self.assertFalse(neighbors(.25, .5, 30, earlier=1, later=2, keys=[]))
        self.assertEqual(neighbors(.5, .5, 24, earlier=0, later=2), ())

    def test_tint_contours_and_falloff(self):
        image = Image.new("RGBA", (64, 64))
        image.paste((22, 33, 55, 255), (16, 8, 45, 36))
        colors = ("#ff0000", "#0000ff")
        before = image.tobytes()
        for i, color in ((-1, (255, 0, 0, 255)), (1, (0, 0, 255, 255))):
            result = paint([(Neighbor(.1, i), image)], "line", colors)
            self.assertEqual(result.getpixel((16, 22)), color)
            self.assertEqual(result.getpixel((21, 22))[3], 0)
        weak = paint([(Neighbor(.2, -2), image)], "natural", colors)
        self.assertTrue(0 < weak.getpixel((21, 22))[3] < 200)
        self.assertEqual(before, image.tobytes())

    async def test_only_new_neighbors_open_an_export_renderer(self):
        tool = Onion()
        calls = []

        async def export(_target, opts, **kwargs):
            calls.append(kwargs["samples"])
            self.assertFalse(opts.include_manual)
            self.assertTrue(kwargs["guides"])

            async def frames():
                for t in kwargs["samples"]:
                    yield Image.new("RGBA", (50, 60), (22, int(t * 24), 42, 192))
            return frames()

        doc = SimpleNamespace(export_animation=export)
        for i in range(1, 11):
            items = neighbors(i / 12, 1., 24, earlier=1, later=1)
            request = ((1, 5, "run", (50, 60)), items, "tint")
            self.assertTrue((await tool.render(doc, request, lambda: False)).startswith(b"\x89PNG"))
            await tool.render(doc, (*request[:2], "line"), lambda: False)
        self.assertEqual([len(x) for x in calls], [2, *([1] * 9)])
        self.assertEqual(len(tool.frames), 10)
        with self.assertRaises(InterruptedError):
            await tool.render(doc, request, lambda: True)
        tool.reset()
        self.assertFalse(tool.frames)
