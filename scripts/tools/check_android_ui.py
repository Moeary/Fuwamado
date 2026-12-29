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
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

from playwright.sync_api import sync_playwright
from web_smoke import ARGS, moving, play

ORIGIN = "https://appassets.androidplatform.net/"
PORT = """() => {
    window.records = [];
    const messages = new MessageChannel();
    messages.port1.onmessage = ({data}) => {
        const request = JSON.parse(data);
        records.push(request);
        const result = {open: 'opened', wallpaper: 'ready', write: 'next', finish: 'saved'}[request.action];
        if (result) messages.port1.postMessage(JSON.stringify({id: request.id, result}));
    };
    window.postMessage('fuwamado-documents', location.origin, [messages.port2]);
}"""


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
        verify_transfer(apk, page.evaluate("records"))
        button("打开壁纸播放器").wait_for()
        tap("返回舞台")
        button("预览动态壁纸").wait_for()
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
                    print(f"{path.name}: packaged UI and simulated Android port passed", flush=True)
                finally:
                    page.context.close()
        browser.close()


if __name__ == "__main__":
    main()
