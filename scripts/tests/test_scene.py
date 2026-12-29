"""Scene packages, stage geometry and byte comparisons through animated exporters."""
import json
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path

from isolation import isolate

isolate()

from PIL import Image

from app.core.animation_render import ExportOptions, SourceFileError, _write
from app.core.scene import MAX_LAYERS, Asset, Layer, Scene
from app.presentation.scene_edit import Draft, append


class SceneTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        local = tempfile.TemporaryDirectory()
        self.addCleanup(local.cleanup)
        self.root = Path(local.name)
        self.background = self.root / "背景.png"
        self.foreground = self.root / "foreground.png"
        Image.new("RGB", (2, 1), (32, 64, 96)).save(self.background)
        image = Image.new("RGBA", (32, 16))
        image.paste((255, 16, 0, 196), (0, 0, 16, 16))
        image.save(self.foreground)
        self.scene = append(Scene(), [self.background, self.foreground]).update(1, front=True, opacity=.5)
        self.actor = Image.new("RGBA", (32, 16))
        self.actor.paste((0, 255, 0, 255), (4, 0, 28, 16))

    def test_planes_order_alpha_and_intersection(self):
        layers = self.scene.prepare(self.actor.size)
        frame = layers.render(self.actor)
        self.assertEqual(frame.getpixel((31, 3)), (32, 64, 96, 255))
        self.assertEqual(frame.getpixel((17, 3)), (0, 255, 0, 255))
        self.assertEqual(frame.getpixel((10, 3)), (98, 163, 0, 255))
        self.assertEqual(self.actor.getpixel((10, 3)), (0, 255, 0, 255))
        self.assertEqual(self.scene.update(1, flip=True).prepare((32, 16)).front.tobytes(),
                         layers.front.transpose(Image.Transpose.FLIP_LEFT_RIGHT).tobytes())
        for fit, rect in (("cover", (0, 0, 48, 48)), ("contain", (0, 12, 48, 36)), ("stretch", (0, 0, 48, 48))):
            self.assertEqual(self.scene.update(0, fit=fit).prepare((48, 48)).behind.getbbox(), rect)
        self.assertIsNone(self.scene.update(0, x=2).prepare((32, 16)).behind.getbbox())
        self.assertEqual(self.scene.update(1, x=.25).prepare((32, 16)).front.getbbox(), (8, 0, 24, 16))
        self.assertIsNone(self.scene.update(1, visible=False).prepare((32, 16)).front)

    def test_draft_history_and_limits(self):
        trial = Draft(self.scene)
        trial.pan(.25, -.4)
        trial.pan(.5, -.1)
        trial.undo()
        self.assertEqual(trial.scene, self.scene)
        trial.undo(True)
        self.assertEqual((trial.layer.x, trial.layer.y), (.75, -.5))
        trial.copy()
        trial.move(-1)
        trial.edit(x=.33)
        trial.move(1)
        self.assertEqual(trial.order, [2, 1, 0])
        self.assertEqual(trial.index, 2)
        self.assertEqual(trial.layer.x, .33)
        self.assertIsNone(trial.neighbor(1))
        trial.remove()
        self.assertEqual(trial.layer.x, .75)
        with self.assertRaises(ValueError):
            trial.edit(y=float("nan"))
        with self.assertRaises(ValueError):
            Scene((trial.layer,) * (MAX_LAYERS + 1)).check()

    def test_archive_safe_and_portable(self):
        path = self.root / "scene.zip"
        repeated = Scene((*self.scene.layers, replace(self.scene.layers[0], flip=True)))
        repeated.save(path)
        with zipfile.ZipFile(path) as archive:
            metadata = archive.read("scene.json")
            self.assertNotIn(str(self.root).encode(), metadata)
            self.assertEqual(len(archive.namelist()), 3)
        self.background.unlink()
        new = Scene.load(path)
        self.assertIs(new.layers[0].asset, new.layers[2].asset)
        self.assertIsNone(new.layers[0].asset.source)
        self.assertEqual(new.prepare((13, 23)).behind.tobytes(), repeated.prepare((13, 23)).behind.tobytes())
        new.save(path)
        with zipfile.ZipFile(path, "a") as archive:
            archive.writestr("../other", b"")
        before = path.read_bytes()
        with self.assertRaises(ValueError):
            Scene.load(path)
        with self.assertRaises(SourceFileError):
            self.scene.save(path)
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaises(ValueError):
            Asset.read("../path", self.foreground)
        data = json.loads(metadata)
        data["layers"][0]["x"] = True
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("scene.json", json.dumps(data))
            for i in range(2):
                archive.writestr(f"{i}.png", self.foreground.read_bytes())
        with self.assertRaises(ValueError):
            Scene.load(path)
        with self.assertRaises(SourceFileError):
            self.scene.save(self.foreground)

    async def test_pose_animation_and_preview_same_result(self):
        options = ExportOptions("pose", 32, 16, fps=10, end=.2, scene=self.scene)
        expected = self.scene.prepare((32, 16)).render(self.actor)

        async def output(path, opt):
            async def images():
                for i in range(opt.frames):
                    yield self.actor if not i else Image.new("RGBA", (32, 16))
            return await _write(images(), path, opt, lambda _p: None, lambda: False)

        with self.assertRaises(SourceFileError):
            await output(self.background, replace(options, include_scene=False))
        frame = await output(None, replace(options, include_scene=False))
        self.assertEqual(self.actor.tobytes(), frame.tobytes())
        for fmt in ("pose", "apng", "webp"):
            opt = replace(options, format=fmt, lossless_webp=True)
            with self.subTest(fmt=fmt):
                preview = await output(None, opt)
                self.assertEqual(expected.tobytes(), preview.convert("RGBA").tobytes())
                path = await output(self.root / fmt, opt)
                with Image.open(path) as image:
                    self.assertEqual(expected.tobytes(), image.convert("RGBA").tobytes())
                    if opt.frames > 1:
                        image.seek(1)
                        self.assertEqual(image.convert("RGBA").getpixel((17, 3)), (32, 64, 96, 255))

    def test_oriented_input_without_exif(self):
        path = self.root / "photo.jpg"
        image = Image.new("RGB", (13, 21))
        exif = image.getexif()
        exif[274] = 6
        exif[270] = "private"
        image.save(path, exif=exif)
        row = Layer(Asset.load(path))
        self.assertEqual(row.asset.size, (21, 13))
        self.assertNotIn(b"private", row.asset.png)
