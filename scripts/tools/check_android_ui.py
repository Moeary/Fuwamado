"""Run the editor from the actual APK in Chromium, with a stand-in for the Activity's message port.

    pixi run -e web python scripts/tools/check_android_ui.py dist/Fuwamado-Android-*.apk

The Java Activity, native renderer and system wallpaper still need a device check.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import mimetypes
import re
import sqlite3
import tarfile
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

from playwright.sync_api import sync_playwright
from web_smoke import ARGS, accessible, moving, play

ORIGIN = "https://appassets.androidplatform.net/"
PORT = """() => {
    window.records = [];
    const messages = new MessageChannel();
    messages.port1.onmessage = async ({data}) => {
        const request = JSON.parse(data);
        if (request.action.startsWith("library.")) {
            const response = await window.testLibrary(request);
            messages.port1.postMessage(JSON.stringify({id: request.id, result: 'ok', ...response}));
            return;
        }
        records.push(request);
        const result = {open: 'opened', wallpaper: 'ready', write: 'next', finish: 'saved'}[request.action];
        if (result) messages.port1.postMessage(JSON.stringify({id: request.id, result}));
    };
    window.postMessage('fuwamado-documents', location.origin, [messages.port2]);
}"""


class LibraryPort:
    """A fresh Android filesystem outside the page. Force pagination when reloading it."""
    def __init__(self, *, interrupt=False):
        self.revision = 0
        self.files = {}
        self.pending = self.name = None
        self.read = set()
        self.writes = []
        self.interrupt = interrupt
        self.aborted = False

    def __call__(self, request):
        action = request["action"].removeprefix("library.")
        assert request.get("revision", self.revision) == self.revision
        if action == "list":
            after = request["after"]
            page = [(k, size, modified) for k, (size, _, modified) in self.files.items()][after:after + 3]
            return dict(files=page, revision=self.revision, after=after + len(page))
        if action == "read":
            self.read.add(request["name"])
            return dict(data=self.files[request["name"]][1][request["part"]])
        if action == "begin":
            assert self.pending is None
            self.pending = self.files.copy()
        elif action == "abort":
            assert self.pending is not None
            assert self.name not in self.files, "A partial transfer must not become visible"
            self.aborted = True
            self.pending = None
        elif action == "put":
            self.name = request["name"]
            self.pending[self.name] = (request["size"], [], request["modified"])
        elif action == "remove":
            del self.pending[request["name"]]
        elif action == "write":
            parts = self.pending[self.name][1]
            if self.interrupt and self.name.endswith("/lumi.json") and parts:
                self.interrupt = False  # simulate a failed second block, followed by normal storage
                return {"result": "error"}
            parts.append(request["data"])
        elif action == "commit":
            for size, blocks, modified in self.pending.values():
                assert isinstance(modified, int) and modified > 0
                assert sum(len(base64.b64decode(block, validate=True)) for block in blocks) == max(0, size)
            self.writes.extend(k for k, entry in self.pending.items() if self.files.get(k) is not entry)
            self.files, self.pending = self.pending, None
            self.revision += 1
            return dict(revision=self.revision)
        else:
            raise AssertionError(action)
        return {}

    def favorite(self):
        if "library.db" not in self.files:
            return False
        db = sqlite3.connect(":memory:")
        try:
            db.deserialize(b"".join(base64.b64decode(part) for part in self.files["library.db"][1]))
            assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
            row = db.execute("SELECT relative,mtime_ns FROM models WHERE favorite=1").fetchone()
            if row:
                relative, mtime_ns = row
                stamp, = (modified for name, (_, _, modified) in self.files.items() if name.endswith("/" + relative))
                assert mtime_ns == stamp * 1_000_000, (relative, mtime_ns, stamp)
            return bool(row)
        finally:
            db.close()


def sample_zip(apk):
    content = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(apk.read("assets/site/app.tar.gz"))) as source, ZipFile(content, "w") as out:
        for item in source:
            if item.isfile() and item.name.startswith("native/examples/lumi/"):
                data = source.extractfile(item).read()
                if item.name.endswith("/lumi.json"):
                    data += b" " * (2 * 96 * 1024)  # exercise more than two native blocks
                out.writestr("Lumi/" + Path(item.name).name, data)
    return content.getvalue()


def verify_transfer(apk, records):
    """The wallpaper player's entry point is called idle even when the user chose wave."""
    actions = [item["action"] for item in records]
    # The worker always releases each ticket with abort, also on success.
    assert actions[:3] == ["open", "abort", "wallpaper"] and actions[-2:] == ["finish", "abort"], actions
    assert set(actions[3:-2]) == {"write"}, actions
    assert records[0]["id"] == records[1]["id"] != records[2]["id"]
    assert all(item["id"] == records[2]["id"] for item in records[2:])
    raw = b"".join(base64.b64decode(item["data"], validate=True) for item in records[3:-2])
    assert len(raw) == records[2]["size"]
    with ZipFile(io.BytesIO(apk.read("assets/lumi.zip"))) as original:
        wave = json.loads(original.read("lumi.json"))["animations"]["wave"]
    with ZipFile(io.BytesIO(raw)) as archive:
        assert archive.testzip() is None
        model, = (name for name in archive.namelist() if name.endswith(".json"))
        assert {model[:-5] + ".atlas", "lumi.png"} <= set(archive.namelist())
        assert json.loads(archive.read(model))["animations"] == {"idle": wave}


def exercise(page, apk):
    errors = []
    wallpaper = "assets/lumi.zip" in apk.namelist()
    storage = LibraryPort(interrupt=wallpaper)
    page.expose_function("testLibrary", storage)

    def intercept(route, request):
        if not request.url.startswith(ORIGIN):
            errors.append("Request outside APK: " + urlsplit(request.url).netloc)
            return route.abort()
        path = unquote(urlsplit(request.url).path).lstrip("/") or "index.html"
        try:
            body = apk.read("assets/site/" + path)
        except KeyError:
            return route.fulfill(status=404)
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if path.endswith((".js", ".mjs")):
            mime = "text/javascript"
        route.fulfill(body=body, content_type=mime)

    def console(message):
        if message.type == "error" or re.search("Traceback|overflowed|could not be loaded|Player error", message.text):
            errors.append(message.text)

    def button(label):
        return page.get_by_role("button", name=re.compile(label)).first

    def tap(label):
        button(label).tap(force=True)
        page.wait_for_timeout(420)  # wait for Flutter transitions before the next gesture

    def back():
        assert page.evaluate("window.fuwamadoBack()")
        page.wait_for_timeout(450)

    page.on("console", console)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.context.route("**/*", intercept)
    page.goto(ORIGIN)
    page.evaluate(PORT)
    play(page, mobile=True)
    moving(page)
    assert button("^壁纸$").count() == int(wallpaper)
    assert not button("^桌面$|Steam").count()
    assert not page.evaluate("window.fuwamadoBack()")
    tap("^编排")
    tap("动作串联")
    button("预览与导出").wait_for()
    back()
    button("^编排").wait_for()
    moving(page)
    tap("^工具$")
    tap("Spine 版本转换")
    button("^返回").wait_for()
    back()
    button("^PSD 回写").wait_for()
    assert not page.evaluate("window.fuwamadoBack()")
    if wallpaper:
        tap("^壁纸$")
        tap("打开壁纸播放器")
        page.wait_for_function("records.some(x => x.action === 'open')")
        tap("选择模型")
        back()
        tap("返回舞台")
        button("预览动态壁纸").wait_for()
        tap("^壁纸$")
        tap("选择模型")
        play(page, mobile=True)
        page.get_by_role("group", name=re.compile("wave")).first.tap(force=True)
        page.wait_for_timeout(600)
        tap("^放置$")
        page.wait_for_function("records.filter(x => x.action === 'abort').length === 2")
        first = page.evaluate("records")
        verify_transfer(apk, first)
        button("打开壁纸播放器").wait_for()
        tap("预览当前动作")
        page.wait_for_function("records.filter(x => x.action === 'abort').length === 3")
        verify_transfer(apk, first[:2] + page.evaluate("records")[len(first):])
        button("打开壁纸播放器").wait_for()
        tap("返回舞台")
        button("预览动态壁纸").wait_for()
    tap("^资源库$")
    with page.expect_file_chooser() as opened:
        button("^添加 ZIP").tap()
    opened.value.set_files(dict(name="test.zip", mimeType="application/zip", buffer=sample_zip(apk)))
    tap("^收藏$")
    button("^取消收藏").wait_for()
    for _ in range(60):
        if storage.favorite():
            break
        page.wait_for_timeout(150)
    assert storage.favorite(), "No favorite in the native copy of library.db"
    assert storage.aborted == wallpaper, "The failed transfer must be rolled back and retried"
    assert len([key for key in storage.writes if key.endswith("/lumi.png")]) == 1, storage.writes
    assert any(len(parts) > 2 for _, parts, _ in storage.files.values()), "Missing multi-block file"
    previous = storage.revision
    storage.writes.clear()
    page.reload()
    page.evaluate(PORT)
    accessible(page)
    button("^取消收藏").wait_for()
    assert "library.db" in storage.read and any(key.endswith("/lumi.png") for key in storage.read)
    tap("^去舞台播放")
    page.get_by_role("group", name=re.compile("idle")).first.wait_for()
    moving(page)
    for _ in range(50):
        if storage.revision > previous:
            break
        page.wait_for_timeout(150)
    assert storage.revision > previous and storage.favorite()
    assert not any(key.endswith(("/lumi.json", "/lumi.png")) for key in storage.writes), storage.writes
    assert not errors, errors[:6]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path, nargs="+")
    args = parser.parse_args()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", args=ARGS)
        for path in args.apk:
            with ZipFile(path) as apk:
                page = browser.new_page(viewport={"width": 390, "height": 796}, locale="zh-CN", is_mobile=True,
                                        has_touch=True, user_agent=pw.devices["Pixel 5"]["user_agent"], service_workers="block")
                try:
                    exercise(page, apk)
                    print(f"{path.name}: packaged UI, SQLite restore and simulated Android port passed", flush=True)
                finally:
                    page.context.close()
        browser.close()


if __name__ == "__main__":
    main()
