"""Run Fuwamado for a browser:

    pixi run serve
    pixi run serve --root ~/Models --host 0.0.0.0 --port 8550

It listens on this computer only unless ``--host`` says otherwise, and lets
nobody in without the token it prints (``FUWAMADO_TOKEN`` sets a fixed one).
Its library, settings and results are apart from the desktop app's.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import socket
import sys
import webbrowser
from pathlib import Path

from ..paths import app_data_dir

LOCAL = ("127.0.0.1", "localhost", "::1")
SESSION_SECONDS = 600  # a tab that was closed or lost its connection; its renderer stops at once


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="pixi run serve", description="Fuwamado in a browser")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on; 0.0.0.0 is every network")
    parser.add_argument("--port", type=int, default=8550)
    parser.add_argument("--data", type=Path, help="data folder (library, settings, uploads, results)")
    parser.add_argument("--root", type=Path, action="append", default=[], help="folder of this computer the page may open; repeatable")
    parser.add_argument("--max-upload", type=int, default=4096, metavar="MB")
    parser.add_argument("--no-open", action="store_true", help="do not open the page here")
    return parser.parse_args(argv)


def create(token: str, port: int, roots: tuple[Path, ...], max_upload: int):
    """The ASGI application. The environment of ``main`` has to be set before."""
    import flet_anim as anim

    from ..paths import temp_dir
    from ..ui.remote import page_session
    from ..ui.services.transfer import Links
    from .files import Files
    from .guard import Guard

    files = Files(max_upload)
    Links.offer, Links.open_ticket, Links.close_ticket = files.offer, files.open_ticket, files.close_ticket
    Links.send_page, Links.roots = "/send", roots
    app = anim.web_app(page_session, app_name="Fuwamado", app_short_name="Fuwamado", app_description="Live2D and Spine model studio",
                       upload_dir=str(temp_dir()), max_upload_size=max_upload, secret_key=secrets.token_hex(32),
                       session_timeout_seconds=SESSION_SECONDS)
    files.add_to(app)
    return Guard(app, token, port)


def main() -> int:
    args = parse_args(sys.argv[1:])
    os.environ["FUWAMADO_EDITION"] = "server"
    if args.data or not os.environ.get("FUWAMADO_DATA_DIR"):
        os.environ["FUWAMADO_DATA_DIR"] = str((args.data or app_data_dir() / "server").expanduser().resolve())
    roots = tuple(dict.fromkeys(p.expanduser().resolve() for p in args.root))
    if wrong := [str(p) for p in roots if not p.is_dir()]:
        print(f"Not a folder: {', '.join(wrong)}", file=sys.stderr)
        return 2
    with socket.socket(socket.AF_INET6 if ":" in args.host else socket.AF_INET) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((args.host, args.port))
        except OSError as exc:
            print(f"Port {args.port} cannot be used: {exc.strerror}", file=sys.stderr)
            return 2

    from .. import bootstrap

    bootstrap.prepare_environment()
    bootstrap.prepare()
    import uvicorn

    token = os.environ.get("FUWAMADO_TOKEN") or secrets.token_urlsafe(24)
    try:
        app = create(token, args.port, roots, args.max_upload * 1_000_000)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    address = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '::') else args.host}:{args.port}/"
    print(f"\nFuwamado: {address}?token={token}\nData:     {os.environ['FUWAMADO_DATA_DIR']}")
    if args.host not in LOCAL:
        print("Other computers can reach this. The connection is not encrypted: outside a trusted network put a "
              "reverse proxy with HTTPS in front or use an SSH tunnel.")
    print("Ctrl+C ends it.\n", flush=True)
    server = uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port, ws="websockets-sansio", timeout_graceful_shutdown=8,
                                           log_level="warning", access_log=False))

    async def run() -> None:
        if not args.no_open:
            asyncio.get_running_loop().call_later(1, webbrowser.open, f"{address}?token={token}")
        await server.serve()

    try:
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop if os.name == "nt" else None) as runner:
            runner.run(run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
