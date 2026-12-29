"""Unicode search, result order and unambiguous stage time expressions."""
import unittest

from isolation import isolate

isolate()

from app.presentation.commands import Entry, position, search


class SearchTest(unittest.TestCase):
    def test_order_and_prefix(self):
        entries = (Entry("gaze", "添加头部视线", "命令", None, "head gaze"), Entry("head", "head", "Bones", None, item=True),
                   Entry("head2", "Head Top", "Bones", None, item=True), Entry("play", "播放", "命令", None, "play"))
        self.assertEqual(search(entries, "ＨＥＡＤ"), [entries[1], entries[2], entries[0]])
        self.assertEqual(search(entries, "@Head  Top"), [entries[2]])
        self.assertEqual(search(entries, ">头部"), [entries[0]])
        self.assertEqual(search(entries, "> head"), [entries[0]])
        self.assertEqual(search(entries, "", ["play"])[0], entries[3])

    def test_location(self):
        for text, target in ((" 30f", 1.25), ("24 帧", 1.), ("1.5s", 1.5), (".25 秒", .25), ("1:00.000", 60.)):
            self.assertEqual(position(text, 24., 60.), target)
        for text in ("#3", "60", "30000f", "60.01s", "1:60", "5x", "NaN", "0.1f", "-1s", "s"):
            self.assertIsNone(position(text, 24., 60.))
