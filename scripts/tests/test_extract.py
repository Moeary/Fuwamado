"""Packages made from the public models, through extraction and the page's store."""
from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from isolation import ROOT, isolate

isolate()

import flet_anim as anim
from packages import write_lpk, write_wpk

from app.core.loading import load_model
from app.studio import toolchain
from app.ui.stores import extract

MODELS = ROOT / ".models"


def spine_wrapper(source: Path, folder: Path) -> Path:
    """The model0.json ViewerEX puts around a Spine export."""
    for name in ("spineboy-pro.skel", "spineboy.atlas", "spineboy.png"):
        shutil.copy(source / name, folder / name)
    model = folder / "model0.json"
    model.write_text(json.dumps({"version": "4.0", "type": "9", "skeleton": "spineboy-pro.skel", "atlases": [
        {"atlas": "spineboy.atlas", "tex_names": ["spineboy.png"], "textures": ["spineboy.png"]}]}), encoding="utf-8")
    return model


class ExtractStoreTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.store = extract.ExtractStore(SimpleNamespace(page=None, notify=lambda *_a, **_k: None))
        self.store.set_output(str(self.root / "out"))

    async def draw(self, path: Path) -> None:
        frame = await (await asyncio.to_thread(load_model, path)).preview(width=160, height=160, timeout=40)
        self.assertTrue(any(frame.pixels), f"{path} is empty")

    @unittest.skipUnless(all((MODELS / name).is_file() for name in (
        "live2d/Haru/Haru.model3.json", "live2d/Hiyori/Hiyori.model3.json", "spine/4.0/spineboy/spineboy-pro.skel")),
        "run `pixi run models` first")
    async def test_packages(self):
        packages, steam, loose = (self.root / name for name in ("packages", "steam", "loose"))
        for folder in (packages, steam, loose):
            folder.mkdir()
        write_lpk(MODELS / "live2d/Hiyori/Hiyori.model3.json", packages / "hiyori.lpk")
        haru = write_lpk(MODELS / "live2d/Haru/Haru.model3.json", steam / "haru.lpk", steam=True)
        write_wpk(haru, steam / "config.json", packages / "haru.wpk")
        write_lpk(spine_wrapper(MODELS / "spine/4.0/spineboy", loose), packages / "spineboy.lpk", character="spineboy")
        (packages / "broken.lpk").write_bytes(b"not a package")
        self.assertEqual(await self.store.add([packages]), 4)
        self.assertEqual(await self.store.add([packages]), 0)  # already queued
        converts = toolchain.spine_converter_library() is not None
        self.store.set_convert(converts)
        await self.store.start()
        tasks = {t.plan.path.name: t for t in self.store.state.tasks}
        self.assertEqual({n: t.status for n, t in tasks.items()}, {
            "hiyori.lpk": extract.DONE, "haru.wpk": extract.DONE, "spineboy.lpk": extract.DONE,
            "broken.lpk": extract.FAILED})
        self.assertTrue(tasks["broken.lpk"].message)
        self.assertEqual(self.store.state.progress, 1.0)
        self.assertTrue(self.store.state.log)
        for name, kind in (("hiyori.lpk", "live2d"), ("haru.wpk", "live2d"), ("spineboy.lpk", "spine")):
            entry = tasks[name].output / "model0.json"
            if kind == "spine" and converts:
                # Directory enumeration can return the JSON report before the actual skeleton.
                report, = self.root.glob("out/**/spine_converted/*/spine_conversion_report.json")
                entry = Path(json.loads(report.read_text(encoding="utf-8"))["skeleton_path"])
                self.assertEqual(entry.parent, report.parent)
            self.assertEqual(anim.detect(entry), kind)
            if anim.available(kind):
                await self.draw(entry)

    @unittest.skipUnless((MODELS / "live2d/Hiyori/Hiyori.model3.json").is_file(), "needs Hiyori")
    async def test_pictures_only(self):
        package = write_lpk(MODELS / "live2d/Hiyori/Hiyori.model3.json", self.root / "hiyori.lpk")
        await self.store.add([package])
        self.store.set_textures_only(True)
        self.addCleanup(self.store.set_textures_only, False)
        await self.store.start()
        files = [p for p in (self.root / "out").rglob("*") if p.is_file()]
        self.assertTrue(files)
        self.assertEqual({p.suffix for p in files}, {".png"})

    @unittest.skipUnless((MODELS / "live2d/Haru/Haru.model3.json").is_file(), "needs Haru")
    async def test_workshop(self):
        item = self.root / "Steam/steamapps/workshop/content/616720/42"
        item.mkdir(parents=True)
        write_lpk(MODELS / "live2d/Haru/Haru.model3.json", item / "haru.lpk", steam=True)
        await self.store.scan_workshop(str(self.root / "Steam"))
        self.assertEqual([i.id for i in self.store.state.workshop], ["42"])
        self.store.choose(("42",))
        self.assertEqual(await self.store.queue_chosen(), 1)
        await self.store.start()
        self.assertEqual(self.store.state.tasks[0].status, extract.DONE)


if __name__ == "__main__":
    unittest.main()
