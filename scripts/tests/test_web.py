"""The server and browser editions: who gets in, where sent files go, what the pages offer."""
import asyncio
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from contextvars import ContextVar
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

from isolation import ROOT, isolate

isolate()

import flet_anim
from pages import PageCase

from app import edition
from app.core import psd_moved, results
from app.core.runtimes import LEFT_OUT, LICENSE_REQUIRED, RuntimeStatus
from app.paths import received_dir, temp_dir
from app.server import __main__ as server
from app.server.guard import Guard
from app.ui import routes
from app.ui.components import folder_dialog
from app.ui.services import transfer
from app.ui.stores.phone import PhoneStore
from app.ui.stores.tools import CONVERT, PSD
from app.wasm.saving import Saves

SERVER = mock.patch.dict(os.environ, {"FUWAMADO_EDITION": "server"})
TOKEN = "a-token-of-the-tests"


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()


class GuardTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.reached = 0

        async def app(_scope, _receive, send):
            self.reached += 1
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        self.guard = Guard(app, TOKEN, 8550)

    async def ask(self, kind="http", method="GET", path="/", query="", body=b"", **headers):
        sent = []

        async def receive():
            return {"type": "http.request", "body": body} if kind == "http" else {"type": "websocket.connect"}

        async def send(message):
            sent.append(message)

        scope = {"type": kind, "method": method, "path": path, "query_string": query.encode(),
                 "headers": [(k.encode(), v.encode()) for k, v in {"host": "localhost:8550", **headers}.items()]}
        await self.guard(scope, receive, send)
        return sent[0]

    async def test_only_the_token_opens(self):
        self.assertEqual((await self.ask())["status"], 401)
        self.assertEqual((await self.ask(query="token=wrong"))["status"], 401)
        self.assertEqual((await self.ask(cookie="fuwamado-8550=wrong"))["status"], 401)
        self.assertEqual((await self.ask(path="/download/x", query=f"token={TOKEN}"))["status"], 401)
        self.assertEqual((await self.ask(method="POST", path="/login", body=b"token=wrong"))["status"], 401)
        self.assertEqual(self.reached, 0)
        entered = await self.ask(query=f"token={TOKEN}")
        cookie = dict(entered["headers"])[b"set-cookie"].decode()
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertEqual((await self.ask(cookie=cookie.split(";")[0]))["status"], 200)

    async def test_other_sites_are_refused(self):
        cookie = f"fuwamado-8550={TOKEN}"
        for origin in ("https://example.org", "http://localhost:9000", "null", "http://[broken", "file://localhost:8550"):
            self.assertEqual((await self.ask(method="PUT", path="/send/a/b", cookie=cookie, origin=origin))["status"], 403)
            self.assertEqual((await self.ask("websocket", cookie=cookie, origin=origin))["type"], "websocket.close")
        self.assertEqual((await self.ask("websocket", cookie=cookie))["type"], "websocket.close")
        self.assertEqual((await self.ask("websocket", origin="http://localhost:8550"))["type"], "websocket.close")
        self.assertEqual(self.reached, 0)
        await self.ask("websocket", cookie=cookie, origin="http://localhost:8550")
        self.assertEqual(self.reached, 1)

    def test_short_tokens_are_refused(self):
        with self.assertRaises(ValueError):
            Guard(None, "short", 1)

    async def test_form_and_qr_share_the_same_cookie(self):
        token = "案内/?# +;%" + TOKEN
        self.guard = Guard(self.guard.app, token, 8550)
        form = await self.ask()
        self.assertEqual(dict(form["headers"])[b"referrer-policy"], b"strict-origin")
        body = urlencode({"token": token})
        for auth in (await self.ask(query=body), await self.ask(method="POST", path="/login", body=body.encode(),
                                                               origin="http://localhost:8550")):
            headers = dict(auth["headers"])
            self.assertEqual(headers[b"referrer-policy"], b"no-referrer")
            self.assertEqual(headers[b"cache-control"], b"no-store")
            cookie = headers[b"set-cookie"].decode("ascii").split(";")[0]
            self.assertEqual((await self.ask(cookie=cookie))["status"], 200)


class PhoneAccess(unittest.IsolatedAsyncioTestCase):
    def test_explicit_lan(self):
        args = server.parse_args([])
        self.assertEqual(args.host, "127.0.0.1")
        self.assertFalse(args.lan)
        self.assertTrue(server.parse_args(["--lan"]).lan)
        self.assertEqual(server.access_url("::", 1234, "a+b"), "http://[::1]:1234/?token=a%2Bb")
        with mock.patch.object(sys, "stderr", io.StringIO()):
            for flags in (["--lan", "--host", "0.0.0.0"], ["--port", "0"], ["--port", "65536"], ["--max-upload", "-1"]):
                self.assertRaises(SystemExit, server.parse_args, flags)

    def test_lan_never_falls_back_to_all_addresses(self):
        with mock.patch.object(server.socket, "socket") as sock, mock.patch.object(server.socket, "getaddrinfo") as lookup:
            address = sock.return_value.__enter__.return_value.getsockname
            lookup.return_value = [(None, None, None, None, ("127.0.0.1", 0))]
            for ip in ("127.0.0.1", "0.0.0.0", "172.32.0.1", "198.18.0.2", "169.254.1.1"):
                address.return_value = (ip, 0)
                self.assertIsNone(server.private_address())
            lookup.return_value.append((None, None, None, None, ("192.168.3.4", 0)))
            self.assertEqual(server.private_address(), "192.168.3.4")
            for ip in ("10.5.0.1", "172.31.255.8", "192.168.100.100"):
                address.return_value = (ip, 0)
                self.assertEqual(server.private_address(), ip)

    async def test_no_interface_and_no_nested_server(self):
        shell = mock.Mock()
        phone = PhoneStore(shell)
        with SERVER:
            self.assertFalse(phone.available())
            self.assertFalse(await phone.start())
        with mock.patch.object(server, "private_address", return_value=None):
            self.assertFalse(await phone.start())
        self.assertFalse(phone.state.busy or phone.state.running or phone.url)
        shell.failed.assert_called_once()

    async def test_loopback_pairing_and_shutdown(self):
        from app.ui.smoke import _phone

        phone = PhoneStore(mock.Mock())
        self.addAsyncCleanup(phone.stop, closing=True)
        with tempfile.TemporaryDirectory() as desktop_assets, mock.patch.dict(
                os.environ, FLET_ASSETS_DIR=desktop_assets, FLET_WEB_RENDERER="auto"):
            self.assertTrue(await _phone(phone))
        self.assertFalse(phone.state.running or phone.url)
        self.assertTrue(await phone.start(local_only=True))
        self.assertFalse(await phone.start(local_only=True))
        process = phone._process
        self.assertTrue(phone.url.startswith("http://127.0.0.1:"))
        await phone.stop(closing=True)
        self.assertIsNotNone(process.returncode)
        self.assertFalse(await phone.start(local_only=True))
        self.assertFalse(phone.state.running or phone.url)

    async def test_shutdown_uses_each_open_tabs_page_context_once(self):
        from app.ui import remote

        tab = ContextVar("tab", default="server")
        closed = []
        sessions = remote.Sessions()
        for name in ("one", "two"):
            shell = mock.Mock()
            shell.editor.player = shell.viewer.player = None
            shell.page.update.side_effect = lambda: closed.append(tab.get())
            shell.release = mock.AsyncMock()
            token = tab.set(name)
            with mock.patch.object(remote, "open_page", mock.AsyncMock(return_value=shell)):
                await sessions.open(shell.page)
            tab.reset(token)
        await sessions.close()
        await sessions.close()
        self.assertCountEqual(closed, ["one", "two"])
        self.assertEqual(tab.get(), "server")
        self.assertFalse(sessions.active)


class SentFiles(Folder):
    def test_names_stay_inside(self):
        self.assertEqual(transfer.inside(self.root, "a/b.png"), self.root / "a/b.png")
        self.assertEqual(transfer.inside(self.root, "a\\b.png"), self.root / "a/b.png")
        self.assertEqual(transfer.inside(self.root, "/etc/x"), self.root / "etc/x")
        (self.root / "way").symlink_to("/")
        for name in ("", "..", "../x", "a/../../x", "a\\..\\..\\x", "C:\\x", "way/x", "a\0b"):
            with self.assertRaises(ValueError, msg=name):
                transfer.inside(self.root, name)

    def test_a_kept_folder_moves_to_the_models(self):
        for expected in ("Raptor", "Raptor (2)"):
            sent = transfer.incoming()
            (sent / "Raptor").mkdir()
            (sent / "Raptor/a.json").write_text("{}")
            kept = folder_dialog.settle(sent, True)
            self.assertEqual(kept.parent, received_dir())
            self.assertTrue((kept / "a.json").is_file(), expected)
        self.assertEqual(len(list(received_dir().glob("Raptor*"))), 2)

    def test_folders_are_packed_with_their_name(self):
        (self.root / "Out/sub").mkdir(parents=True)
        (self.root / "Out/sub/a.txt").write_text("a")
        with zipfile.ZipFile(transfer.pack(self.root / "Out")) as archive:
            self.assertEqual(archive.namelist(), ["Out/sub/a.txt"])

    def test_old_ones_are_removed(self):
        old, new = transfer.incoming(), transfer.incoming()
        result = temp_dir() / "results/psd/Old"
        result.mkdir(parents=True)
        past = time.time() - results.KEPT - 60
        for path in (old, result):
            os.utime(path, (past, past))
        self.assertGreaterEqual(results.sweep(), 2)
        self.assertEqual((old.exists(), result.exists(), new.exists()), (False, False, True))


class MovedPsd(Folder):
    def project(self, before: str) -> Path:
        folder = self.root / "psd"
        (folder / "snapshots/one").mkdir(parents=True)
        (folder / "snapshots/one/model.json").write_text("{}")
        (folder / "psd").mkdir()
        (folder / "psd/Hat.psd").write_bytes(b"")
        metadata = folder / "psd/Hat.lpkpsd.json"
        slash = "\\" if "\\" in before else "/"
        metadata.write_text(json.dumps({"source_model": slash.join((before, "snapshots", "one", "model.json")),
                                        "layers": [{"file": slash.join((before, "psd", "a.png")), "name": "/not/a/path"}]}))
        return metadata

    def test_paths_follow_the_folder(self):
        for before in ("/home/someone/work/psd", "D:\\work\\psd"):
            with self.subTest(before):
                metadata = self.project(before)
                self.assertEqual(psd_moved.receive(self.root), ([self.root / "psd/psd/Hat.psd"], []))
                data = json.loads(metadata.read_text())
                self.assertEqual(data["source_model"], str(self.root / "psd/snapshots/one/model.json"))
                self.assertEqual(data["layers"], [{"file": str(self.root / "psd/psd/a.png"), "name": "/not/a/path"}])
                shutil.rmtree(self.root / "psd")

    def test_without_its_model(self):
        self.project("/x/psd")
        (self.root / "psd/snapshots/one/model.json").unlink()
        self.assertEqual(psd_moved.receive(self.root), ([], [self.root / "psd/psd/Hat.psd"]))


class RemotePages(PageCase):
    async def asyncSetUp(self):
        SERVER.start()
        self.addCleanup(SERVER.stop)
        await super().asyncSetUp()

    async def test_pages_render(self):
        self.assertTrue(edition.remote())
        self.shell.select(routes.TOOLS)
        self.assertTrue(await self.texts())
        for tool in (PSD, CONVERT):
            self.shell.show_tool(tool)
            await self.texts()
            self.shell.go_back()
            self.assertEqual(self.shell.state.destination, routes.TOOLS)
        for route in (routes.LIBRARY, routes.EXTRACT, routes.SETTINGS):
            self.shell.select(route)
            self.assertTrue(await self.texts(), route)

    async def test_results_are_temporary(self):
        self.assertTrue(Path(self.shell.tools.psd.state.output).is_relative_to(temp_dir()))
        self.assertTrue(Path(self.shell.extract.state.output).is_relative_to(temp_dir()))


@unittest.skipUnless(importlib.util.find_spec("fastapi"), "needs the web environment: pixi run -e web test web")
class Addresses(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from fastapi import FastAPI

        from app.server.files import Files

        self.files, self.app = Files(1000), FastAPI()
        self.files.add_to(self.app)

    async def ask(self, method, path, body=b""):
        sent = []

        messages = [{"type": "http.request", "body": body, "more_body": False}]

        async def receive():
            if not messages:
                await asyncio.Event().wait()  # the client stays connected
            return messages.pop()

        async def send(message):
            sent.append(message)

        await self.app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path,
                        "raw_path": path.encode(), "root_path": "", "scheme": "http", "query_string": b"", "headers": []}, receive, send)
        return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:])

    async def test_a_folder_arrives(self):
        folder, arrived = transfer.incoming(), asyncio.get_running_loop().create_future()
        self.files.open_ticket("key", folder, arrived)
        self.assertEqual((await self.ask("PUT", "/send/key/Model/a.txt", b"abc"))[0], 204)
        self.assertEqual((folder / "Model/a.txt").read_bytes(), b"abc")
        self.assertEqual((await self.ask("PUT", "/send/key/../../x", b"abc"))[0], 400)
        self.assertEqual((await self.ask("PUT", "/send/other/a.txt", b"abc"))[0], 404)
        self.assertEqual((await self.ask("PUT", "/send/key/big", b"x" * 2000))[0], 413)
        self.assertEqual((await self.ask("POST", "/send/key"))[0], 204)
        self.assertEqual(await arrived, 1)
        self.assertEqual((await self.ask("PUT", "/send/key/late", b"abc"))[0], 404)

    async def test_downloads(self):
        file = transfer.outgoing() / "a.txt"
        file.write_bytes(b"abc")
        self.assertEqual(await self.ask("GET", self.files.offer(file)), (200, b"abc"))
        self.assertEqual((await self.ask("GET", "/download/guess"))[0], 404)
        self.assertEqual(await self.ask("GET", "/favicon.png"), (200, (ROOT / "app/server/web/favicon.png").read_bytes()))
        self.assertEqual((await self.ask("GET", "/assets/fonts/notosanssc/../../../../pixi.toml"))[0], 404)


class BrowserGraphics(unittest.TestCase):
    def test_spine_players_share_a_context_but_restore_independent_bindings(self):
        js = mock.Mock()
        canvas = js.OffscreenCanvas.new
        gl = canvas.return_value.getContext.return_value
        gl.getParameter.return_value = 4096
        gl.checkFramebufferStatus.return_value = gl.FRAMEBUFFER_COMPLETE
        gl.isContextLost.return_value = False
        gl.createFramebuffer.side_effect = ["base", "stage", "preview"]
        gl.createTexture.side_effect = ["tiny", "stage-image", "preview-image"]
        spec = importlib.util.spec_from_file_location("app.wasm.gl", ROOT / "app/wasm/gl.py")
        module = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"js": js, "pyodide.ffi": mock.Mock()}):
            spec.loader.exec_module(module)
        gl.getParameter.side_effect = [4096, 4096, "shader1", "vertices1", "buffer1",
                                       4096, "shader2", "vertices2", "buffer2"]
        stage = module.SpineContext(320, 200)
        stage.use()
        stage.remember_bindings()
        preview = module.SpineContext(900, 600)
        preview.use()
        preview.remember_bindings()
        canvas.assert_called_once_with(1, 1)
        stage.use()
        stage.begin()
        gl.useProgram.assert_called_with("shader1")
        gl.bindVertexArray.assert_called_with("vertices1")
        gl.bindBuffer.assert_called_with(gl.ARRAY_BUFFER, "buffer1")
        gl.bindFramebuffer.assert_called_with(gl.FRAMEBUFFER, "stage")
        preview.use()
        gl.useProgram.assert_called_with("shader2")
        preview.close()
        gl.deleteFramebuffer.assert_called_once_with("preview")
        gl.deleteTexture.assert_called_once_with("preview-image")
        gl.getExtension.assert_not_called()
        stage.use()
        stage.begin()
        gl.viewport.assert_called_with(0, 0, 320, 200)
        stage.close()
        self.assertIsNone(module._current)


class BrowserLive2D(unittest.TestCase):
    """What app/wasm/live2d.js must offer to flet-anim's bridge, which calls it by name."""

    NATIVE = Path(flet_anim.__file__).parent / "live2d/native"

    def setUp(self):
        self.script = (ROOT / "app/wasm/live2d.js").read_text(encoding="utf-8")

    def test_every_function_of_the_core(self):
        used = set(re.findall(r"\bcsm((?:Get|Set|Has|Revive|Initialize|Update|Read|Reset)\w+)", (self.NATIVE / "core.cpp").read_text(encoding="utf-8")))
        self.assertGreater(len(used), 45)
        header = (ROOT / "scripts/tools/cubism_web/Live2DCubismCore.h").read_text(encoding="utf-8")
        for name in used:
            self.assertRegex(header, rf"\bcsm{name}\(")
            if not re.fullmatch(r"Get(Parameter|Part|Drawable|Offscreen)Count", name):  # made in a loop
                self.assertRegex(self.script, rf'(?m)^    {name}: \["|"{name.removeprefix("Get")}"')

    def test_every_function_of_opengl(self):
        """With the same arguments: WebAssembly refuses a call through another signature."""
        used = re.findall(r"X\((\w+), (\w+), \((.*)\)\)", (self.NATIVE / "GL/glew.h").read_text(encoding="utf-8"))
        self.assertGreater(len(used), 45)

        def letter(kind: str) -> str:
            return "v" if kind == "void" else "f" if kind == "GLfloat" else "i"

        for result, name, arguments in used:
            signature = letter(result) + "".join(letter(a.strip()) for a in arguments.split(",") if a.strip())
            self.assertIn(f'    {name}: ["{signature}", ', self.script)

    def test_who_can_set_it_up(self):
        off = RuntimeStatus((), False, LICENSE_REQUIRED)
        self.assertTrue(off.live2d_offered)
        with SERVER:
            self.assertFalse(off.live2d_offered)
        with mock.patch.object(edition, "current", return_value=edition.BROWSER):
            self.assertTrue(off.live2d_offered)
            self.assertFalse(RuntimeStatus((), False, LEFT_OUT).live2d_offered)


class BrowserSaves(unittest.IsolatedAsyncioTestCase):
    async def test_urgent_writes_are_serial_and_coalesced(self):
        started, resume, repeated = asyncio.Event(), asyncio.Event(), asyncio.Event()
        calls = []

        async def write():
            calls.append("begin")
            started.set()
            await resume.wait()
            calls.append("end")
            if len(calls) == 4:
                repeated.set()

        saves = Saves(lambda: 1, write, self.fail, interval=60)
        task = asyncio.create_task(saves.run())
        try:
            saves.request()
            await asyncio.wait_for(started.wait(), 1)
            saves.request()
            saves.request()
            await asyncio.sleep(0)
            self.assertEqual(calls, ["begin"])
            resume.set()
            await asyncio.wait_for(repeated.wait(), 1)
            self.assertEqual(calls, ["begin", "end"] * 2)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_failed_save_is_retried_and_warns_once(self):
        warnings, recovered = [], asyncio.Event()
        write = mock.AsyncMock(side_effect=[OSError("full"), OSError("full"), None])

        async def sync():
            await write()
            recovered.set()

        saves = Saves(lambda: 0, sync, warnings.append, interval=0.01)
        with self.assertLogs("app.wasm.saving", "WARNING"):
            task = asyncio.create_task(saves.run())
            try:
                await asyncio.wait_for(recovered.wait(), 1)
                self.assertEqual(len(warnings), 1)
                self.assertEqual(write.await_count, 3)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


class BrowserSite(unittest.TestCase):
    SITE = ROOT / "dist/web"

    def test_cache_only_fetches_enabled_renderers(self):
        with mock.patch.object(sys, "path", [str(ROOT / "scripts/tools"), *sys.path]):
            import wasm
        for renderer in ("canvaskit", "auto"):
            with tempfile.TemporaryDirectory() as folder:
                site = Path(folder)
                (site / "manifest.json").write_text("{}")
                (site / "index.html").write_text(f'<head>flet.webRenderer="{renderer}"</head>')
                (site / "flutter_bootstrap.js").write_text("flutterConfig.renderer = flet.webRenderer\n    serviceWorkerSettings: {},")
                both = {"main.dart.js", "canvaskit/chromium/canvaskit.wasm", "canvaskit/canvaskit.wasm"}
                automatic = {"canvaskit/skwasm.wasm", "canvaskit/wimp.js", "main.dart.wasm", "main.dart.mjs"}
                for name in both | automatic:
                    (site / name).parent.mkdir(parents=True, exist_ok=True)
                    (site / name).touch()
                wasm.offline_site(site)
                cache = (site / "flutter_service_worker.js").read_text(encoding="utf-8")
                for name in both | automatic:
                    needed = renderer == "auto" or name in both
                    self.assertEqual((site / name).exists(), needed)
                    self.assertEqual(name in cache, needed)

    def test_offline_installation_and_cache_updates(self):
        with mock.patch.object(sys, "path", [str(ROOT / "scripts/tools"), *sys.path]):
            import wasm
        with tempfile.TemporaryDirectory() as folder:
            site = Path(folder)
            py = site / "pyodide/python.exe"
            py.parent.mkdir()
            font = site / "font%5B1%5D.ttf"
            revisions = []
            for data in (b"first", b"again"):
                py.touch()
                font.write_bytes(data)
                (site / "manifest.json").write_text('{"name":"Fuwamado"}')
                (site / "index.html").write_text("<head></head>")
                (site / "flutter_bootstrap.js").write_text("load({\n    serviceWorkerSettings: { version: 1 },\n})")
                wasm.offline_site(site)
                manifest = json.loads((site / "manifest.json").read_bytes())
                self.assertEqual([manifest[k] for k in ("scope", "id", "start_url")], ["./"] * 3)
                self.assertEqual(manifest["orientation"], "any")
                self.assertFalse(py.exists())
                self.assertIn("document.baseURI", (site / "index.html").read_text())
                self.assertNotIn("serviceWorkerSettings", (site / "flutter_bootstrap.js").read_text())
                worker = (site / "flutter_service_worker.js").read_text(encoding="utf-8")
                self.assertIn("font%255B1%255D.ttf", worker)
                self.assertNotIn("python.exe", worker)
                revisions.append(re.search(r'prefix \+ "([a-f0-9]{64})"', worker)[1])
            self.assertNotEqual(*revisions)

    @unittest.skipUnless((SITE / "index.html").is_file(), "needs pixi run build-wasm")
    def test_it_is_complete(self):
        text = (self.SITE / "index.html").read_text(encoding="utf-8")
        self.assertIn('new URL("pyodide/pyodide.mjs"', text)
        self.assertEqual((self.SITE / "favicon.png").read_bytes(), (ROOT / "app/server/web/favicon.png").read_bytes())
        for name in ("send.html", "pyodide/pyodide.mjs", "packages/opencv_python.zip"):
            self.assertTrue((self.SITE / name).is_file(), name)
        self.assertTrue(any((self.SITE / "assets/fonts/notosanssc").rglob("*.woff2")))

    @unittest.skipUnless(importlib.util.find_spec("flet_cli"), "needs the web environment")
    def test_live2d_only_when_asked_and_never_its_core(self):
        with mock.patch.object(sys, "path", [str(ROOT / "scripts/tools"), *sys.path]):
            import wasm
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(wasm, "STAGE", Path(folder)):
            bridge = Path(folder) / "native/live2d/flet_cubism.so"
            bridge.parent.mkdir(parents=True)
            bridge.write_bytes(b"\0asm")
            self.assertRaises(SystemExit, wasm.audit)
            wasm.audit(live2d=True)
            (Path(folder) / "live2dcubismcore.min.js").touch()
            self.assertRaises(SystemExit, wasm.audit, live2d=True)


if __name__ == "__main__":
    unittest.main()
