"""Fuwamado — entry point.

    pixi run start
    pixi run start -- --open path/to/model.json

Development options:

    --open PATH        open this model
    --add-folder PATH  add this folder to the library
    --route NAME       library / viewer / editor / extract / tools / settings
    --viewport WxH     window size
    --theme MODE       auto / light / dark, for this run only
    --lang LANG        zh / en / ja (saved: point FUWAMADO_DATA_DIR elsewhere for checks)
    --shot FILE.png    save a screenshot after start-up and quit

``FUWAMADO_SMOKE_REPORT=FILE`` runs the start-up check of scripts/tools/build.py
(app/ui/smoke.py) instead; packaged apps do not pass arguments on every platform.

The same file starts the browser edition (app/wasm); the server edition is ``python -m app.server``.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

if sys.platform == "emscripten":  # the browser edition: set before app/paths.py is read
    os.environ.setdefault("FUWAMADO_DATA_DIR", "/data")
    os.environ.setdefault("FUWAMADO_TEMP_DIR", "/tmp/fuwamado")
    os.environ.setdefault("FLET_ANIM_CONFIG_DIR", "/data/live2d")  # the acceptance of Live2D's agreements lasts, too

from app import bootstrap

bootstrap.prepare_environment()  # before flet_anim looks for its native runtimes

import flet as ft
import flet_anim as anim

from app.ui import routes
from app.ui.app import mount


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="fuwamado")
    parser.add_argument("--open", type=Path)
    parser.add_argument("--add-folder", type=Path)
    parser.add_argument("--route", choices=routes.DESTINATIONS, default="")
    parser.add_argument("--viewport", default="1280x800")
    parser.add_argument("--theme", choices=("auto", "light", "dark"), default="")
    parser.add_argument("--lang", choices=("zh", "en", "ja"), default="")
    parser.add_argument("--shot", type=Path)
    parser.add_argument("--wait", type=float, default=2.0, help="seconds before --shot")
    args, _unknown = parser.parse_known_args(argv)  # packaged runs may add their own
    return args


async def main(page: ft.Page) -> None:
    args = parse_args(sys.argv[1:])
    page.title = "Fuwamado"
    page.padding = 0
    width, height = (int(v) for v in args.viewport.lower().split("x"))
    page.window.min_width, page.window.min_height = min(720, width), min(520, height)
    page.window.width, page.window.height = width, height
    # Known to the client before the window changes, or it would not report the new size;
    # the shell takes over the handler.
    page.on_resize = lambda _e: None
    page.enable_screenshots = bool(args.shot)
    page.update()  # now: the client's first resize event would overwrite a size not sent yet
    await asyncio.to_thread(bootstrap.prepare)
    shell = mount(page, size=(width, height), theme_override=args.theme, language_override=args.lang)
    await shell.start()
    if report := os.environ.get("FUWAMADO_SMOKE_REPORT"):
        from app.ui import smoke

        await smoke.run(shell, Path(report))
        return
    if args.add_folder:
        await shell.library.add_folder(str(args.add_folder))
    if args.open:
        await shell.open_model(args.open.expanduser().resolve())
    if args.route:
        shell.select(args.route)
    if args.shot:
        try:
            await asyncio.sleep(args.wait)
            data = await page.take_screenshot(pixel_ratio=1)
            if not data:
                raise RuntimeError("The window gave no picture; it must be visible")
            await asyncio.to_thread(args.shot.write_bytes, data)
        finally:
            await shell.close()


if __name__ == "__main__":
    if sys.platform == "emscripten":
        from app.wasm import start

        start.run()
    else:
        anim.run_desktop(main)
