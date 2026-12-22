"""Start the browser edition in headless Chrome and see whether its interface comes up.

    pixi run -e web python scripts/tools/web_smoke.py [--site dist/web] [--shot web-smoke.png]

Fails when the interface is not there in time, or when the page or Python reports an error.
"""
from __future__ import annotations

import argparse
import functools
import http.server
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
READY = "Fuwamado is ready"  # app/wasm/start.py prints it
SETTLE = 6  # seconds: the first page is drawn and OpenCV arrives
# Without a graphics card WebGL runs on the processor.
ARGS = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_args) -> None:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--site", type=Path, default=ROOT / "dist/web")
    parser.add_argument("--shot", type=Path, help="save a picture of the page here")
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    if not (args.site / "index.html").is_file():
        raise SystemExit(f"No site in {args.site}. Run: pixi run build-wasm")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(args.site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    lines, errors = [], []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", args=ARGS)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.on("console", lambda message: lines.append(message.text))
        page.on("pageerror", lambda error: errors.append(str(error)))
        started = time.monotonic()
        page.goto(f"http://127.0.0.1:{server.server_port}/")
        while not (ready := any(READY in line for line in lines)) and time.monotonic() - started < args.timeout:
            page.wait_for_timeout(200)
        seconds = time.monotonic() - started
        page.wait_for_timeout(SETTLE * 1000)
        if args.shot:
            page.screenshot(path=str(args.shot))
        browser.close()
    server.shutdown()
    errors += [line for line in lines if "Traceback" in line or "could not be loaded" in line]
    if errors or not ready:
        raise SystemExit("\n".join(["The browser edition did not start properly", *errors, "Console:", *lines[-40:]]))
    print(f"The browser edition was ready after {seconds:.1f} s")


if __name__ == "__main__":
    main()
