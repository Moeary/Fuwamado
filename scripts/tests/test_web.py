"""The server and browser editions: who gets in, where sent files go, what the pages offer."""
import asyncio
import importlib.util
import json
import os
import shutil
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from isolation import ROOT, isolate

isolate()

from pages import PageCase

from app import edition
from app.core import psd_moved, results
from app.paths import received_dir, temp_dir
from app.server.guard import Guard
from app.ui import routes
from app.ui.components import folder_dialog
from app.ui.services import transfer
from app.ui.stores.tools import MCP, PSD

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
        for origin in ("https://example.org", "http://localhost:9000", "null"):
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
        for tool in (PSD, MCP):
            self.shell.tools.show(tool)
            await self.texts()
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
        self.assertEqual((await self.ask("GET", "/assets/fonts/notosanssc/../../../../pixi.toml"))[0], 404)


class BrowserSite(unittest.TestCase):
    SITE = ROOT / "dist/web"

    @unittest.skipUnless((SITE / "index.html").is_file(), "needs pixi run build-wasm")
    def test_it_is_complete(self):
        text = (self.SITE / "index.html").read_text(encoding="utf-8")
        self.assertIn('new URL("pyodide/pyodide.mjs"', text)
        for name in ("send.html", "pyodide/pyodide.mjs", "packages/opencv_python.zip"):
            self.assertTrue((self.SITE / name).is_file(), name)
        self.assertTrue(any((self.SITE / "assets/fonts/notosanssc").rglob("*.woff2")))


if __name__ == "__main__":
    unittest.main()
