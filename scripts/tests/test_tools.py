"""The tools page and its stores on the official samples."""
import asyncio
import json
import shutil
import socket
import tempfile
import unittest
from pathlib import Path

from isolation import ROOT, isolate

isolate()

from pages import PageCase
from PIL import Image

from app.i18n import tr
from app.studio import toolchain
from app.ui import routes
from app.ui.stores import mcp
from app.ui.stores.convert import DONE, FAILED
from app.ui.stores.tools import CONVERT, MOD, PSD

MODELS = ROOT / ".models"
HARU = MODELS / "live2d/Haru/Haru.model3.json"


class ToolsTest(PageCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.shell.select(routes.TOOLS)
        self.tools = self.shell.tools

    async def test_every_tool_renders(self):
        for tool, text in ((CONVERT, tr("Convert between Spine versions", "在 Spine 版本之间转换", "")), (MOD, tr("Skins that change with a click", "点击换装包", "")),
                           (PSD, tr("Turn edited PSDs back into textures", "将编辑后的 PSD 写回贴图", ""))):
            self.shell.show_tool(tool)
            self.assertIn(text, await self.texts(), tool)

    async def test_back_to_where_it_was_opened(self):
        self.shell.select(routes.EDITOR)
        self.shell.show_tool(MOD)
        self.shell.show_extract("files")
        self.shell.go_back()
        self.assertEqual((self.shell.state.destination, self.tools.state.tool), (routes.TOOL, MOD))
        self.shell.go_back()
        self.assertEqual(self.shell.state.destination, routes.EDITOR)
        self.shell.select(routes.SETTINGS)
        self.shell.enter(routes.VIEWER)  # the stage opens as it was left
        self.assertEqual(self.shell.state.destination, routes.EDITOR)

    async def test_an_exported_psd_opens_its_tool(self):
        exported, plain = self.root / "Hat.psd", self.root / "plain.psd"
        exported.write_bytes(b"")
        (self.root / "Hat.lpkpsd.json").write_text("{}", encoding="utf-8")
        Image.new("RGB", (4, 4)).save(plain.with_suffix(".png"))
        plain.with_suffix(".png").rename(plain)
        await self.shell.open_model(exported)
        self.assertEqual((self.shell.state.destination, self.tools.psd.state.psds), (routes.TOOL, (exported,)))
        await self.shell.open_model(plain)
        self.assertEqual((self.shell.state.destination, self.shell.viewer.state.kind), (routes.VIEWER, "image"))

    @unittest.skipUnless(MODELS.is_dir() and toolchain.spine_converter_library(), "needs the samples and the converter")
    async def test_conversion_goes_on_after_a_failure(self):
        self.shell.show_tool(CONVERT)
        store = self.tools.convert
        broken = self.root / "broken.json"
        broken.write_text(json.dumps({"skeleton": {"spine": "4.2.1"}, "bones": 5}), encoding="utf-8")
        self.assertEqual(await store.add([broken, MODELS / "spine/4.2/raptor/raptor-pro.json"]), 2)
        self.assertEqual(await store.add([broken]), 0)
        self.assertEqual(store.state.items[1].version[:3], "4.2")
        store.state.output = str(self.root / "out")
        self.assertEqual(await store.start(), (1, 1))
        await asyncio.sleep(0)
        self.assertEqual([i.status for i in store.state.items], [FAILED, DONE])
        result = store.state.items[1].result
        self.assertTrue(json.loads(result.skeleton_path.read_text(encoding="utf-8"))["skeleton"]["spine"].startswith("3.8"))
        self.assertIn("raptor-pro.json", await self.texts())

    @unittest.skipUnless(HARU.is_file() and toolchain.find_cubism_core(), "needs the local Haru model and Cubism Core")
    async def test_package_of_two_skins(self):
        store = self.tools.mod
        self.shell.show_tool(MOD)
        await store.create("Haru")
        self.addCleanup(lambda: shutil.rmtree(store.project.project_dir, ignore_errors=True))
        await store.add([HARU])
        paint = self.root / "Blue"
        paint.mkdir()
        for path in (HARU.parent / "Haru.2048").glob("*.png"):
            with Image.open(path) as image:
                Image.new("RGBA", image.size, (0, 0, 255, 255)).save(paint / path.name)
        await store.add([paint])
        self.assertEqual([m["skin_name"] for m in store.models], [tr("Original", "原皮", ""), "Blue"])
        main, blue = store.models
        self.assertEqual(sorted(store.mapping(blue)), [0, 1])
        store.map(blue["id"], {1: store.mapping(blue)[1]})
        self.assertEqual(sorted(store.mapping(store.models[1])), [1])
        self.assertIn(tr("1 of 2 replaced", "替换 1 / 2", ""), await self.texts())

        shown = await store.preview(blue["id"])
        textures = json.loads(shown.read_text(encoding="utf-8"))["FileReferences"]["Textures"]
        with Image.open(shown.parent / textures[1]) as image:
            self.assertEqual(image.convert("RGBA").getpixel((5, 5)), (0, 0, 255, 255))
        shutil.rmtree(shown.parent)

        with self.assertRaises(RuntimeError):  # two skins and nothing to click
            await store.export(self.root)
        store.set_trigger(store.triggers()[0]["id"])
        target = await store.export(self.root)
        self.assertTrue({"model0.json", "model1.json", "skin_manifest.json"} <= {p.name for p in target.iterdir()})
        store.rename("Haru 2")
        self.assertEqual([k.name for k in store.state.known], ["Haru 2"])
        with self.assertRaises(RuntimeError):  # pictures alone cannot be the main model
            store.remove(main["id"])

    async def test_psd_needs_its_description(self):
        store = self.tools.psd
        first, second = self.root / "a.psd", self.root / "b.psd"
        first.touch()
        second.touch()
        store.add([first, second])
        self.assertEqual(store.missing(), [first, second])
        store.shift(1, -1)
        self.assertEqual((store.state.psds, store.state.name), ((second, first), "b"))
        store.remove(second)
        other = self.root / "other.lpkpsd.json"
        other.write_text("{}", encoding="utf-8")
        store.state.metadata = other
        self.assertEqual(store.missing(), [])

    async def test_mcp_server_starts_and_stops(self):
        store = self.tools.mcp
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        store.set_port(port)
        store.set_workspace(str(self.root / "work"))
        self.assertIn(str(port), store.config())
        await store.start()
        for _ in range(300):
            if store.state.phase != mcp.STARTING:
                break
            await asyncio.sleep(0.1)
        self.assertEqual((store.state.phase, store.state.error), (mcp.RUNNING, ""))
        with self.assertRaises(ValueError):
            store.set_port(0)
        await asyncio.wait_for(store.stop(), 10)
        self.assertEqual(store.state.phase, mcp.STOPPED)
