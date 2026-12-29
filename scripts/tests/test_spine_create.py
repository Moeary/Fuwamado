"""Create layered and frame-switched models without a source skeleton."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from isolation import isolate

isolate()

import flet_anim as anim
from PIL import Image, ImageDraw
from render_checks import assert_render

from app.core.spine_create import VERSIONS, Board, Settings
from app.spine import EditorSpine
from app.studio.animation_editing import AnimationEditingError
from app.studio.editor_session import SpineEditorSession


class CreationTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.first, self.last = self.root / "帧 2.png", self.root / "帧 10.png"
        for path, x, color in ((self.first, 8, "red"), (self.last, 67, "blue")):
            picture = Image.new("RGBA", (96, 64))
            ImageDraw.Draw(picture).rectangle((x, 14, x + 20, 38), fill=color)
            picture.save(path)

    def test_layers_offsets_pivots_hierarchy_and_staging(self):
        board = Board.read([self.last, self.first])
        a, b = board.pieces
        self.assertEqual((a.name, a.size, a.center), ("帧 2", (21, 25), (18.5, 26.5)))
        board = board.change(0, pivot=(10., 34.), parent=b.name)
        board = board.change(1, pivot=(70., 34.), name="root")
        self.assertEqual(board.pieces[0].parent, "root-2")
        with self.assertRaises(AnimationEditingError):
            board.change(1, parent=a.name)
        plan = Settings(keep_canvas=False).plan(board)
        self.assertEqual([s["name"] for s in plan.document["slots"]], ["帧 2", "root-2"])
        self.assertEqual([b["name"] for b in plan.document["bones"]], ["root", "root-2", "帧 2"])
        self.assertEqual(plan.document["bones"][2]["x"], -60)
        data = plan.document["skins"][0]["attachments"]["帧 2"]["帧 2"]
        self.assertEqual((data["x"], data["y"]), (8.5, 7.5))
        dest = self.root / "target"
        with self.assertRaises(InterruptedError):
            plan.save(dest, "model", cancelled=lambda: True)
        self.assertFalse(dest.exists())
        self.assertTrue(plan.save(dest, "模型").exists())
        with self.assertRaises(AnimationEditingError):
            plan.save(dest, "model")
        self.assertEqual(board.change(1, included=False).pieces[0].parent, "root")
        self.assertEqual(board.move(0, 1).pieces[1].name, a.name)
        self.assertEqual(board.preview(0, (96, 64)).getchannel("A").getbbox(), (8, 14, 88, 39))

    def test_psd_visibility_groups_and_canvas(self):
        from psd_tools import PSDImage
        from psd_tools.api.layers import Group, PixelLayer

        path = self.root / "art.psd"
        doc = PSDImage.new("RGBA", (96, 64))
        PixelLayer.frompil(Image.new("RGBA", (7, 6), "blue"), doc, "base", left=6, top=4)
        group = Group.new(doc, "face")
        PixelLayer.frompil(Image.new("RGBA", (11, 7), "red"), group, "eyes", left=18, top=23)
        PixelLayer.frompil(Image.new("RGBA", (7, 6), "green"), group, "eye", left=15, top=24)
        hidden = PixelLayer.frompil(Image.new("RGBA", (64, 40), "black"), doc, "hidden")
        hidden.visible = False
        doc.save(path)
        board = Board.read([path])
        self.assertTrue(board.layered)
        self.assertEqual([p.name for p in board.pieces], ["base", "face"])
        self.assertEqual(board.pieces[-1].size, (14, 7))
        split = Board.read([path], split=True)
        self.assertEqual([p.name for p in split.pieces], ["base", "eyes", "eye"])
        self.assertEqual(split.preview(0, (96, 64)).tobytes(), board.preview(0, (96, 64)).tobytes())

    def test_transparent_frames_and_variable_timing(self):
        path = self.root / "loop.png"
        images = [Image.new("RGBA", (9, 9), color) for color in ("red", (0, 0, 0, 0), "blue")]
        images[0].save(path, save_all=True, append_images=images[1:], duration=[50, 260, 110])
        board = Board.read([path])
        self.assertTrue(board.animated)
        self.assertEqual(len(board.pieces), 3)
        self.assertFalse(board.preview(1, (9, 9), frames=True).getbbox())
        plan = Settings(frames=True).plan(board)
        keys = plan.document["animations"]["idle"]["slots"]["frames"]["attachment"]
        self.assertEqual([k["time"] for k in keys], [0, .05, .31, .42])
        self.assertEqual(Settings(frames=True, fps=6, delays=False).plan(board).manifest["animations"]["idle"]["duration"], .5)

    async def test_layered_and_frame_packages_in_each_runtime(self):
        tested = []
        board = Board.read([self.last, self.first])
        for version in VERSIONS:
            if not anim.available("spine", family=version[:3]):
                continue
            for frames in (False, True):
                tested.append((version, frames))
                with self.subTest(version=version, frames=frames):
                    package = Settings(version, frames=frames, fps=4).plan(board)
                    model = package.save(self.root / str(len(tested)), "木偶")
                    doc = SpineEditorSession.open(model)
                    try:
                        self.assertEqual(doc.project.settings["idle"]["fps"], 4)
                        self.assertTrue(doc.project.settings["idle"]["loop"])
                        actor = EditorSpine(doc.write_preview()[0], animation="idle", loop=False, width=288, height=192, pixel_ratio=1)
                        async with actor.session() as session:
                            first = (await session.frame(0, ("seek", 0.))).image()
                            last = (await session.frame(0, ("seek", .35))).image()
                            if frames:
                                self.assertLess(first.getbbox()[2], 144)
                                self.assertGreater(last.getbbox()[0], 144)
                            else:
                                assert_render(self, first, last)
                                self.assertLess(first.getbbox()[0], 100)
                                self.assertGreater(first.getbbox()[2], 188)
                            self.assertEqual(first.getpixel((144, 96))[3], 0)
                    finally:
                        doc.close()
        if not tested:
            self.skipTest("requires a Spine runtime")
