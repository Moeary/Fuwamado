"""The offline Android shell, the browser files it includes and the document picker."""
import base64
import importlib.util
import io
import json
import sys
import tarfile
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from contextvars import Context
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from isolation import ROOT, isolate

isolate()

from pages import PageCase

from app import edition
from app.ui import routes
from app.ui.components import folder_dialog
from app.ui.services import transfer
from app.ui.stores.tools import CONVERT
from app.version import __version__

with mock.patch.object(sys, "path", [str(ROOT / "scripts/tools"), *sys.path]):
    import android_apk as apk


class Offline(unittest.TestCase):
    def test_playback_dialog_translations_cover_all_layout_strings(self):
        root = apk.SOURCE / "wallpaper/res"
        labels = {value.removeprefix("@string/") for view in ET.parse(root / "layout/playback.xml").iter()
                  for value in view.attrib.values() if value.startswith("@string/")}
        expected = labels | {"play_options", "play_automatic", "play_paused", "play_failed"}
        for folder in ("values", "values-zh", "values-ja"):
            with self.subTest(folder=folder):
                strings = ET.parse(root / folder / "playback.xml").getroot()
                self.assertEqual({s.get("name") for s in strings if s.text and s.text.strip()}, expected)

    def test_staging_requires_each_player_hook_exactly_once(self):
        with tempfile.TemporaryDirectory() as name:
            source = Path(name) / "Playback.java"
            for bad in ("missing", "draw draw"):
                source.write_text(bad, encoding="utf-8")
                with self.assertRaises(SystemExit):
                    apk.android_wallpaper._edit(source, {"draw": "scheduled"})
                self.assertEqual(source.read_text(encoding="utf-8"), bad)
            source.write_text("draw", encoding="utf-8")
            apk.android_wallpaper._edit(source, {"draw": "scheduled"})
            self.assertEqual(source.read_text(encoding="utf-8"), "scheduled")

    def test_only_the_app_origin_enables_native_saves(self):
        location = SimpleNamespace(origin="https://example.org")
        js = SimpleNamespace(location=location, FUWAMADO_WALLPAPER=True)
        with mock.patch.dict(sys.modules, js=js), mock.patch.object(sys, "platform", "emscripten"):
            self.assertFalse(edition.android())
            self.assertFalse(edition.android_wallpaper())
            location.origin = "https://appassets.androidplatform.net"
            self.assertTrue(edition.android())
            self.assertTrue(edition.android_wallpaper())
            del js.FUWAMADO_WALLPAPER
            self.assertFalse(edition.android_wallpaper())
        self.assertFalse(edition.android())

    def test_manifest(self):
        manifest = ET.parse(apk.SOURCE / "AndroidManifest.xml")
        android = "{http://schemas.android.com/apk/res/android}"
        self.assertFalse(manifest.findall("uses-permission"))
        self.assertEqual(manifest.find("application").get(android + "usesCleartextTraffic"), "false")
        # A second editor window cannot acquire the lock for the local library.
        self.assertEqual(manifest.find("application/activity").get(android + "launchMode"), "singleTask")
        self.assertIsNone(manifest.find("application/service"))

    def test_only_the_system_can_bind_the_native_wallpaper(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "AndroidManifest.xml"
            apk.android_wallpaper.manifest(apk.SOURCE / "AndroidManifest.xml", output)
            manifest = ET.parse(output)
        n = "{http://schemas.android.com/apk/res/android}"
        self.assertFalse(manifest.findall("uses-permission"))
        editor, preview = manifest.findall("application/activity")
        self.assertEqual(editor.get(n + "name"), ".MainActivity")
        self.assertEqual(preview.get(n + "exported"), "false")
        service = manifest.find("application/service")
        self.assertEqual(service.get(n + "permission"), "android.permission.BIND_WALLPAPER")
        self.assertEqual(service.get(n + "process"), ":wallpaper")
        self.assertNotEqual(service.get(n + "process"), preview.get(n + "process"))

    def test_wallpaper_payload_has_both_architectures_and_no_extra_files(self):
        player = apk.android_wallpaper
        sample = io.BytesIO()
        with zipfile.ZipFile(sample, "w") as lumi:
            for name in ("lumi.json", "lumi.atlas", "lumi.png"):
                lumi.writestr(name, b"sample")
        files = {name: b"notice" for name in player.ASSETS}
        files["assets/licenses.txt"] = f"FletAnim {player.VERSION}\n".encode()
        files["assets/lumi.zip"] = sample.getvalue()
        for name in player.NATIVE:
            cpu = player.MACHINES[name.split("/")[1]]
            files[name] = b"\x7fELF\x02\x01".ljust(18, b"\0") + cpu.to_bytes(2, "little")

        def check(contents):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                for name, data in contents.items():
                    archive.writestr(name, data)
                archive.writestr("classes.dex", b"never copy this")
            with zipfile.ZipFile(buffer) as archive:
                return player.payload(archive)

        self.assertEqual(check(files), files)
        self.assertRaises(SystemExit, check, {**files, "assets/extra.zip": b"private"})
        self.assertRaises(SystemExit, check, {**files, "lib/x86_64/libfletwall.so": files["lib/arm64-v8a/libfletwall.so"]})
        del files["lib/x86_64/libLive2DCubismCore.so"]
        self.assertRaises(SystemExit, check, files)

    def test_worker_and_index_are_patched_only_once(self):
        index = """<base href="/"><script>flet.webRenderer="canvaskit"</script>
        <script>if (window.isSecureContext && 'serviceWorker' in navigator) {
            navigator.serviceWorker.register('flutter_service_worker.js');
        }</script>"""
        result = apk.android_index(index)
        self.assertIn('src="bridge.js"', result)
        self.assertNotIn("serviceWorker", result)
        for bad in (result, index * 2, index.replace('href="/"', 'href="/sub/"')):
            self.assertRaises(SystemExit, apk.android_index, bad)
        worker = "await import(self.pyodideUrl); await loadPyodide({});"
        result = apk.android_worker(worker)
        self.assertIn("await androidPyodide(self.pyodideUrl)", result)
        self.assertIn("indexURL:", result)
        self.assertRaises(SystemExit, apk.android_worker, worker * 2)
        self.assertRaises(SystemExit, apk.android_worker, result)

    def test_only_the_complete_standard_edition(self):
        with tempfile.TemporaryDirectory() as folder:
            site = Path(folder)
            for name in apk.REQUIRED | {"send.html", "flutter_service_worker.js", "flutter.js.map"}:
                file = site / name
                file.parent.mkdir(exist_ok=True, parents=True)
                file.touch()

            def package(*extra, version=__version__):
                with tarfile.open(site / "app.tar.gz", "w:gz") as archive:
                    project = f'[project]\nname="fuwamado"\nversion="{version}"'.encode()
                    info = tarfile.TarInfo("pyproject.toml")
                    info.size = len(project)
                    archive.addfile(info, io.BytesIO(project))
                    for name in ("native/examples/lumi/lumi.json", "app/wasm/android.pyc", *extra):
                        archive.addfile(tarfile.TarInfo(name))

            for bad in ("native/live2d/license", "flet_cubism.so", "../a", "model.MOC3", "key.jks"):
                package(bad)
                self.assertRaises(SystemExit, apk.assets, site)
            package(version="0.0.0")
            self.assertRaises(SystemExit, apk.assets, site)
            package()
            self.assertEqual(set(apk.assets(site)), apk.REQUIRED | {"bridge.js"})
            (site / "user.moc3").touch()
            self.assertRaises(SystemExit, apk.assets, site)
            (site / "user.moc3").unlink()
            (site / "index.html").unlink()
            self.assertRaises(SystemExit, apk.assets, site)


class Documents(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Emulate the WebView message port. Each reply carries the request ID.
        self.channel = mock.Mock()
        js = mock.Mock()
        js.BroadcastChannel.new.return_value = self.channel
        proxy = SimpleNamespace(create_proxy=lambda fn: mock.Mock(side_effect=fn))
        spec = importlib.util.spec_from_file_location("app.wasm.android", ROOT / "app/wasm/android.py")
        self.module = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"js": js, "pyodide.ffi": proxy}):
            spec.loader.exec_module(self.module)
        self.replies = {"create": ["picker", "ready"], "write": ["next"], "finish": ["saved"], "abort": []}
        self.messages = []

        def process(text):
            message = json.loads(text)
            self.messages.append(message)
            for result in self.replies[message["action"]]:
                for key in ("unrelated", message["id"]):
                    event = {"id": key, "result": result if key == message["id"] else "error"}
                    self.channel.onmessage(SimpleNamespace(data=json.dumps(event)))

        self.channel.postMessage.side_effect = process
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "动作.zip"
        self.source.write_bytes(b"abcdefg" * 40000)

    async def asyncTearDown(self):
        self.assertEqual(self.messages[-1]["action"], "abort")
        self.channel.close.assert_called_once()
        self.channel.onmessage.destroy.assert_called_once()

    async def test_stream(self):
        self.assertTrue(await self.module.save(self.source))
        self.assertEqual(self.messages[0]["name"], self.source.name)
        self.assertEqual(self.messages[0]["size"], self.source.stat().st_size)
        chunks = [base64.b64decode(m["data"]) for m in self.messages if m["action"] == "write"]
        self.assertEqual(len(chunks), 3)
        self.assertEqual(b"".join(chunks), self.source.read_bytes())
        self.assertEqual(self.messages[-2]["action"], "finish")

    async def test_cancel(self):
        self.replies["create"] = ["picker", "cancelled"]
        self.assertFalse(await self.module.save(self.source))
        self.assertEqual([m["action"] for m in self.messages], ["create", "abort"])

    async def test_open_native_player_without_a_document(self):
        self.replies["open"] = ["opened"]
        with mock.patch.object(self.module, "current_language", return_value="ja"):
            self.assertTrue(await self.module.preview())
        self.assertEqual([m["action"] for m in self.messages], ["open", "abort"])
        self.assertEqual(self.messages[0]["language"], "ja")

    async def test_stream_private_zip_without_a_save_picker(self):
        self.replies["wallpaper"] = ["ready"]
        self.assertTrue(await self.module.preview(self.source))
        self.assertEqual([m["action"] for m in self.messages], ["wallpaper", "write", "write", "write", "finish", "abort"])
        self.assertNotIn("path", self.messages[0])
        self.assertEqual(self.messages[0]["size"], self.source.stat().st_size)

    async def test_failed_write(self):
        self.replies["write"] = ["error"]
        with self.assertRaises(OSError):
            await self.module.save(self.source)
        self.assertEqual([m["action"] for m in self.messages], ["create", "write", "abort"])


class AndroidPicker(PageCase):
    async def test_system_back_returns_to_the_owning_flet_page(self):
        channel = mock.Mock()
        js = mock.Mock()
        js.BroadcastChannel.new.return_value = channel
        proxy = SimpleNamespace(create_proxy=lambda fn: mock.Mock(side_effect=fn))
        spec = importlib.util.spec_from_file_location("app.wasm.android", ROOT / "app/wasm/android.py")
        android = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"js": js, "pyodide.ffi": proxy}):
            spec.loader.exec_module(android)
        close = android.bind_back(self.shell)
        channel.postMessage.assert_called_with("home")
        self.shell.enter(routes.TOOLS)
        self.shell.show_tool(CONVERT)
        await self.texts()
        channel.postMessage.assert_called_with("nested")
        # JavaScript invokes the proxy without the Python task's page context.
        Context().run(channel.onmessage, SimpleNamespace(data="back"))
        self.assertEqual(self.shell.state.destination, routes.TOOLS)
        channel.postMessage.assert_called_with("home")
        close()
        channel.close.assert_called_once()
        channel.onmessage.destroy.assert_called_once()
        self.shell.show_tool(CONVERT)
        channel.postMessage.assert_called_with("home")

    async def test_import_without_a_second_browser_tab(self):
        folder = transfer.incoming()
        archive = folder / "model.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("model/data/tex.png", b"texture")
        with (mock.patch.object(edition, "android", return_value=True),
              mock.patch.object(transfer, "incoming", return_value=folder),
              mock.patch.object(transfer, "receive", return_value=[archive]) as pick):
            received = await folder_dialog.ask_folder("Pick", keep=True)
            pick.assert_awaited_once_with("Pick", None, True, folder)
            self.assertEqual((received / "data/tex.png").read_bytes(), b"texture")
            pick.return_value = []
            self.assertIsNone(await folder_dialog.ask_folder("Pick", keep=True))
            self.assertFalse(folder.exists())
