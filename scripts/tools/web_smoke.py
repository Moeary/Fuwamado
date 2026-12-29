"""Open Lumi in a real browser, check moving pixels, rotate, and reload the static app offline.

    pixi run -e web python scripts/tools/web_smoke.py --shot web-smoke.png
    pixi run -e web python scripts/tools/web_smoke.py --server
"""
from __future__ import annotations

import argparse
import contextlib
import functools
import http.server
import io
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
READY = "Fuwamado is ready"
ARGS = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]


class Quiet(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, base="/", **kwargs):
        self.base = base
        super().__init__(*args, **kwargs)

    def log_message(self, *_args) -> None:
        pass

    def translate_path(self, path):
        if not path.startswith(self.base):
            return str(Path(self.directory) / "missing")
        return super().translate_path("/" + path.removeprefix(self.base))


@contextlib.contextmanager
def static_site(site: Path):
    index = site / "index.html"
    if not index.is_file():
        raise SystemExit(f"No site in {site}. Run: pixi run -e web build-wasm")
    base = re.search(r'<base href="([^"]+)"', index.read_text(encoding="utf-8"))[1]
    handler = functools.partial(Quiet, directory=str(site), base=base)
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}{base}", None
        finally:
            server.shutdown()


@contextlib.contextmanager
def local_server():
    """Use a fresh data directory. The temporary token never appears on the command line."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        host, port = probe.getsockname()
    token = secrets.token_urlsafe(24)
    with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryFile() as log:
        env = {k: v for k, v in os.environ.items() if not k.startswith("FUWAMADO_")}
        env.update(FUWAMADO_TOKEN=token, FUWAMADO_DATA_DIR=folder)
        process = subprocess.Popen([sys.executable, "-m", "app.server", "--no-open", "--port", str(port)],
                                   cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=log)
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    with socket.create_connection((host, port), timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise SystemExit("The local service did not start")
            yield f"http://{host}:{port}/", token
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise SystemExit("The local service failed to stop in time") from None
            log.seek(0)
            output = log.read().decode(errors="replace").replace(token, "<redacted>")
            if "Traceback" in output or "Application shutdown failed" in output:
                raise SystemExit("The local service failed:\n" + output[-2600:])


def accessible(page):
    # Flutter draws into a canvas. Activate its accessibility tree to find the actual button.
    page.wait_for_selector("flt-semantics-placeholder, flt-semantics", state="attached")
    placeholder = page.locator("flt-semantics-placeholder")
    if placeholder.count():
        # Flutter's mobile placeholder covers the viewport. Only a click at its
        # center enables semantics there; element.click() supplies (0, 0).
        placeholder.first.evaluate("""element => {
            const box = element.getBoundingClientRect();
            element.dispatchEvent(new MouseEvent("click", {
                bubbles: true, clientX: box.left + box.width / 2, clientY: box.top + box.height / 2
            }));
        }""")
    page.wait_for_selector("flt-semantics", state="attached")


def gallery(page, *, mobile, first, shot):
    """Exercise the actual upload, SQLite, IDBFS and first frame, including a cold offline page."""
    import flet_anim as anim

    def button(pattern):
        return page.get_by_role("button", name=re.compile(pattern)).first

    def enter(label, text):
        field = page.get_by_role("textbox", name=re.compile("^" + label)).first
        field.click()
        # With semantics enabled an unfocused proxy can be an INPUT too. Flutter adds the
        # placeholder when the editor is attached and removes it after accepting the value.
        page.wait_for_function("""label => {
            const el = document.activeElement;
            const name = el?.getAttribute('aria-label') || '';
            return el?.matches('input,textarea') && name.startsWith(label) && name.includes('\\n');
        }""", arg=label)
        page.keyboard.insert_text(text)
        page.wait_for_function("""([label, text]) => {
            const el = document.activeElement;
            const name = el?.getAttribute('aria-label') || '';
            return el?.value === text && name.startsWith(label) && !name.includes('\\n');
        }""", arg=[label, text])

    accessible(page)
    if first:
        sample, content = anim.sample("spine"), io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            for path in sample.parent.iterdir():
                if path.is_file():
                    archive.write(path, "Sky/" + path.name)
        button("^添加文件夹").click()
        with page.expect_file_chooser() as opened:
            button("^选择 ZIP").click()
        opened.value.set_files(dict(name="sky.zip", mimeType="application/zip", buffer=content.getvalue()))
        button("^收藏$").click()
        button("^取消收藏").wait_for()
        button("^编辑").click()
        enter("显示名称", "Sky saved")
        enter("标签", "early，night")
        button("^保存$").click()
    button("^取消收藏").wait_for()
    open_model = button("^去舞台播放")
    open_model.wait_for()
    page.wait_for_timeout(850)
    summary = page.locator("body").aria_snapshot()
    if "Sky saved" not in summary or "#early #night" not in summary:
        raise AssertionError("Missing library details: " + summary[:1200])
    if shot:
        page.screenshot(path=str(shot.with_stem(shot.stem + ("-library" if first else "-reloaded"))))
    if mobile:
        open_model.tap()
    else:
        open_model.click()
    page.get_by_role("group", name=re.compile("idle")).first.wait_for()
    page.wait_for_timeout(800)
    if "Sky saved" not in page.locator("body").aria_snapshot():
        raise AssertionError("The stage did not use the library display name")


def play(page, *, mobile: bool) -> None:
    accessible(page)
    button = page.get_by_role("button", name=re.compile("Lumi"))
    if mobile:
        button.tap()
    else:
        button.click()
    page.get_by_role("group", name=re.compile("idle")).first.wait_for()
    page.wait_for_timeout(800)


def _aqua(image):
    return sum(r < 110 and g > 128 and b > 150 for r, g, b in image.get_flattened_data())


def _picture(page):
    """A resumed server player can mount its controls before its first frame arrives."""
    deadline = time.monotonic() + 10
    while True:
        png = page.screenshot()
        image = Image.open(io.BytesIO(png)).convert("RGB")
        width, height = image.size
        stage = image.crop((0, 56, width if width < 600 else width - 260, int(height * (0.42 if width < 600 else 0.72))))
        if _aqua(stage) >= 250:
            return png, stage
        if time.monotonic() >= deadline:
            raise AssertionError("Lumi did not appear within 10 seconds")
        page.wait_for_timeout(180)


def moving(page) -> None:
    """Require two visible poses. A blank frame followed by a still does not count."""
    _, a = _picture(page)
    page.wait_for_timeout(720)
    _, b = _picture(page)
    changed = sum(ImageChops.difference(a, b).convert("L").histogram()[24:])
    if changed < 250:
        raise AssertionError(f"Lumi is still ({changed} changed pixels)")


def workbench(page, *, mobile: bool, shot: Path | None, restored: bool = False):
    """Reach both timelines and a tool from the actual accessible controls."""
    def button(name):
        return page.get_by_role("button", name=re.compile(name)).first

    def activate(name):
        control = button(name)
        control.wait_for()
        if mobile:
            control.tap(force=True)
        else:
            # WebKit can deliver a zero-duration click entirely between two Flutter frames.
            # Keep a real press across at least one paint when testing the canvas.
            control.click(force=True, delay=60)

    def snapshot(name):
        page.wait_for_timeout(900)
        # The keyboard deliberately folds the picture out of short portrait layouts.
        if name in ("cast", "cast-pair", "sequence", "sequence-short", "sequence-small"):
            png, _ = _picture(page)
        else:
            png = page.screenshot() if shot else None
        if shot:
            shot.with_stem(shot.stem + "-" + name).write_bytes(png)

    if button("^(桌面|Desktop|デスクトップ|壁纸|Wallpaper|壁紙|Steam)").count():
        raise AssertionError("A regular browser must not control the host desktop")
    entry = "^(编排|Arrange|構成)$"
    export = "预览与导出|Preview and export|プレビューと書き出し"
    activate(entry)
    button("^(多角色|Cast|配役)$").wait_for()
    button(entry).wait_for(state="hidden")
    button(export).wait_for()
    snapshot("cast-restored" if restored else "cast")
    if not mobile:
        if not restored:
            activate("^(复制角色|Duplicate|複製)$")
            activate("横向均分站位|Arrange side by side|横に整列")
            snapshot("cast-pair")
        image = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
        for left in (.09, .34):
            half = image.crop((round(image.width * left), 82, round(image.width * (left + .22)), 407))
            if _aqua(half) < 1500:
                raise AssertionError("One of the two cast members was not drawn")
    activate("^(动作串联|Sequence|連結)$")
    button("01.*idle").wait_for()
    snapshot("sequence-restored" if restored else "sequence")
    if not restored:
        activate("^(复制片段|Duplicate|複製)$")
    button("02.*idle").wait_for()
    activate("^(多角色|Cast|配役)$")
    button("01.*idle").wait_for(state="hidden")
    activate("^(动作串联|Sequence|連結)$")
    button("02.*idle").wait_for()
    if "3.20 / 6.40 s" not in page.locator("body").aria_snapshot():
        raise AssertionError("The playhead did not return to the second take")
    if mobile and not restored:
        original = page.viewport_size
        for w, h, name in ((604, 336, "sequence-short"), (320, 568, "sequence-small"), (390, 320, "sequence-keyboard")):
            page.set_viewport_size({"width": w, "height": h})
            snapshot(name)
            button(export).wait_for()
        page.set_viewport_size(original)
        page.wait_for_timeout(850)
    activate("返回预览|Return to preview|プレビューに戻る")
    button(entry).wait_for()
    moving(page)
    if restored:
        return
    activate("^(工具|Tools|ツール)$")
    button("PSD").wait_for()
    snapshot("tools")
    if button("Steam").count():
        raise AssertionError("A browser should not offer Steam Workshop")
    activate("Spine 版本转换|Convert Spine|Spine 変換")
    button("添加文件|Add files|ファイルを追加").wait_for()
    snapshot("convert")
    activate("^(返回|Back|戻る)$")
    button("PSD").wait_for()
    activate("^(舞台|Stage|ステージ)$")
    page.get_by_role("group", name=re.compile("idle")).first.wait_for()
    page.wait_for_timeout(850)
    moving(page)


def android_export(page) -> str:
    """Exercise the narrow editor and verify the actual browser download."""
    edit = page.get_by_role("button", name=re.compile("^(改|Change|編集)$")).first
    # Flutter's full-screen semantics overlay can intercept a locator click.
    edit.tap(force=True)
    # The zoom control is already present while the document is loading.
    # Only the ready editor exposes its bone list and enables export.
    page.get_by_role("textbox", name=re.compile("搜索骨骼|Search bones|ボーンとスロット")).first.wait_for()
    # The icon at the right end of the compact toolbar opens the export menu.
    page.touchscreen.tap(page.viewport_size["width"] - 24, 28)
    item = page.get_by_role("menuitem", name=re.compile("Android"))
    item.wait_for()
    if not item.is_enabled():
        raise AssertionError("Android export stayed disabled in the editor")
    # Flutter exposes the destination bounds before the opening animation ends.
    page.wait_for_timeout(550)
    with page.expect_download() as event:
        item.tap(force=True)
    with zipfile.ZipFile(event.value.path()) as archive:
        models = [name for name in archive.namelist() if name.endswith(".json")]
        if len(models) != 1 or not {"lumi.png", models[0][:-5] + ".atlas"} <= set(archive.namelist()):
            raise AssertionError("Incomplete Android model ZIP")
        if list(json.loads(archive.read(models[0]))["animations"]) != ["idle"] or archive.testzip():
            raise AssertionError("Damaged Android model or unexpected motion list")
    return event.value.url


def check(args, url, token):
    lines, errors = [], []
    failed_requests, verified = [], None
    mobile = not args.desktop
    width, height = (390, 844) if mobile else (1280, 800)
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch() if args.webkit else playwright.chromium.launch(channel="chrome", args=ARGS)
        profile = playwright.devices["iPhone 13" if args.webkit else "Pixel 5"] if mobile else {}
        page = browser.new_page(viewport={"width": width, "height": height}, locale="zh-CN", has_touch=mobile,
                                is_mobile=mobile, user_agent=profile.get("user_agent"))
        page.set_default_timeout(args.timeout * 1000)
        page.on("console", lambda message: lines.append(message.text))
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("requestfailed", lambda req: failed_requests.append((req.url, req.failure)))
        started = time.monotonic()
        try:
            page.goto(url)
            if token:
                page.locator('input[name="token"]').fill(token)
                page.get_by_role("button", name="OK").click()
            if args.library:
                gallery(page, mobile=mobile, first=True, shot=args.shot)
            else:
                play(page, mobile=mobile)
            seconds = time.monotonic() - started
            moving(page)
            if args.shot:
                page.screenshot(path=str(args.shot))
            if args.workbench:
                workbench(page, mobile=mobile, shot=args.shot)
            if mobile:
                page.set_viewport_size({"width": height, "height": width})
                page.wait_for_timeout(1500)
                moving(page)
                if args.shot:
                    page.screenshot(path=str(args.shot.with_stem(args.shot.stem + "-landscape")))
                # Android system overlays can leave this much of the landscape window.
                page.set_viewport_size({"width": 604, "height": 336})
                page.wait_for_timeout(1400)
                moving(page)
                if args.shot:
                    page.screenshot(path=str(args.shot.with_stem(args.shot.stem + "-short")))
                page.set_viewport_size({"width": height, "height": width})
            if not token:
                page.wait_for_function("navigator.serviceWorker.controller?.state === 'activated'")
                page.context.set_offline(True)
                page.reload()
                if args.library:
                    page.set_viewport_size({"width": width, "height": height})
                    gallery(page, mobile=mobile, first=False, shot=args.shot)
                else:
                    play(page, mobile=mobile)
                moving(page)
                if sum(READY in line for line in lines) < 2:
                    errors.append("No confirmed offline restart")
                if args.library and args.workbench:
                    workbench(page, mobile=mobile, shot=args.shot, restored=True)
            if args.android:
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(1000)
                verified = android_export(page)
        except Exception as exc:
            if args.shot:
                page.screenshot(path=str(args.shot.with_stem(args.shot.stem + "-failure")))
            errors.append(str(exc))
        finally:
            browser.close()
    # When a navigation becomes a download WebKit cancels the original request.
    # Only exempt the URL whose ZIP we actually received and checked.
    errors += [f"{urlsplit(target).path} ({reason})" for target, reason in failed_requests
               if target != verified and reason != "net::ERR_ABORTED"]
    errors += [line for line in lines if any(problem in line for problem in
               ("Traceback", "could not be loaded", "RenderFlex overflowed", "too many active WebGL contexts", "Player error in "))]
    if errors:
        report = "\n".join(["Browser playback failed", *errors[:8], "Console:", *lines[-18:]])
        if token:
            report = report.replace(token, "<redacted>")
        raise SystemExit(re.sub(r"/download/[\w-]+", "/download/<redacted>", report))
    print(f"Lumi playing after {seconds:.1f} s. Verified " + ("authenticated service." if token else "offline reload."))
    if args.library:
        print("Verified ZIP import, favorite, display name, tags and playback from the library.")
    if args.workbench:
        print("Verified both arrangements, stage return, tool detail and browser navigation.")
        if args.library and not token:
            print("Reopened an imported model offline and recovered the draft and playhead.")
    if args.android:
        print("Android wallpaper ZIP downloaded and checked.")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--site", type=Path, default=ROOT / "dist/web")
    parser.add_argument("--shot", type=Path)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--server", action="store_true")
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument("--library", action="store_true", help="import a model, edit it and replay it from a saved catalog")
    parser.add_argument("--workbench", action="store_true", help="also check arrangement, responsive tools and back navigation")
    parser.add_argument("--android", action="store_true", help="also export an Android wallpaper ZIP on a phone viewport")
    parser.add_argument("--webkit", action="store_true", help="use the optional Playwright WebKit browser")
    args = parser.parse_args()
    if args.android and args.desktop:
        parser.error("--android needs the phone viewport")
    with local_server() if args.server else static_site(args.site) as (url, token):
        check(args, url, token)


if __name__ == "__main__":
    main()
