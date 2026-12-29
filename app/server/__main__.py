"""Run Fuwamado for a browser:

    pixi run serve
    pixi run serve --lan
    pixi run serve --root ~/Models --host 0.0.0.0 --port 8550

It listens on this computer only unless ``--host`` or ``--lan`` says otherwise, and lets
nobody in without the token it prints (``FUWAMADO_TOKEN`` sets a fixed one).
Its library, settings and results are apart from the desktop app's.
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import os
import secrets
import socket
import sys
import tempfile
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode

from ..paths import app_data_dir

LOCAL = ("127.0.0.1", "localhost", "::1")
SESSION_SECONDS = 600  # a tab that was closed or lost its connection; its renderer stops at once


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="pixi run serve", description="Fuwamado in a browser")
    address = parser.add_mutually_exclusive_group()
    address.add_argument("--host", default="127.0.0.1", help="address to listen on; 0.0.0.0 is every network")
    address.add_argument("--lan", action="store_true", help="listen on a private IPv4 address and show a QR code for a phone on the same trusted network")
    parser.add_argument("--port", type=int, default=8550)
    parser.add_argument("--data", type=Path, help="data folder (library, settings, uploads, results)")
    parser.add_argument("--root", type=Path, action="append", default=[], help="folder of this computer the page may open; repeatable")
    parser.add_argument("--max-upload", type=int, default=4096, metavar="MB")
    parser.add_argument("--no-open", action="store_true", help="do not open the page here")
    parser.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535 or args.max_upload < 1:
        parser.error("Use a port from 1 to 65535 and a positive upload limit")
    return args


def private_address() -> str | None:
    """Ask the routing table, then check the host's addresses. Never fall back to all interfaces."""
    addresses = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect(("192.0.2.1", 9))  # no datagram is sent
            addresses.append(route.getsockname()[0])
    except OSError:
        pass
    try:
        addresses.extend(result[4][0] for result in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    networks = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
    return next((ip for ip in addresses if any(ipaddress.ip_address(ip) in network for network in networks)), None)


def access_url(host: str, port: int, token: str) -> str:
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
    server = f"[{host}]" if ":" in host else host
    return f"http://{server}:{port}/?{urlencode({'token': token})}"


def create(token: str, port: int, roots: tuple[Path, ...], max_upload: int, assets: Path):
    """The ASGI application. The environment of ``main`` has to be set before."""
    import flet as ft
    import flet_anim as anim

    from ..paths import temp_dir
    from ..ui.remote import Sessions
    from ..ui.services.transfer import Links
    from .files import Files, client_assets
    from .guard import Guard

    files = Files(max_upload)
    Links.offer, Links.open_ticket, Links.close_ticket = files.offer, files.open_ticket, files.close_ticket
    Links.send_page, Links.roots = "/send", roots
    sessions = Sessions()
    client_assets(assets)
    # As in the static site, use CanvasKit. WebView 124 advertises WasmGC
    # but fails to start the automatic skwasm client before opening a session.
    app = anim.web_app(sessions.open, app_name="Fuwamado", app_short_name="Fuwamado", app_description="Live2D and Spine model studio",
                       web_renderer=ft.WebRenderer.CANVAS_KIT,
                       assets_dir=str(assets), upload_dir=str(temp_dir()), max_upload_size=max_upload, secret_key=secrets.token_hex(32),
                       session_timeout_seconds=SESSION_SECONDS)
    lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def with_cleanup(application):
        async with lifespan(application) as state:
            try:
                yield state
            finally:
                await sessions.close()

    app.router.lifespan_context = with_cleanup
    files.add_to(app)
    return Guard(app, token, port)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.managed:
        # The bundled desktop runner sets FLET_ASSETS_DIR. Flet Web gives it
        # precedence over our phone index, even when assets_dir is explicit.
        for key in ("FLET_ASSETS_DIR", "FLET_UPLOAD_DIR", "FLET_WEB_PATH", "FLET_SECRET_KEY", "FLET_WEB_RENDERER",
                    "FLET_WEBSOCKET_HANDLER_ENDPOINT", "FLET_UPLOAD_HANDLER_ENDPOINT",
                    "FLET_OAUTH_CALLBACK_HANDLER_ENDPOINT", "FLET_MAX_UPLOAD_SIZE", "FLET_SESSION_TIMEOUT"):
            os.environ.pop(key, None)
    if args.lan:
        if not (address := private_address()):
            print("No private IPv4 address found. Connect to Wi-Fi or specify --host explicitly.", file=sys.stderr)
            return 2
        args.host = address
    os.environ["FUWAMADO_EDITION"] = "server"
    if args.data or not os.environ.get("FUWAMADO_DATA_DIR"):
        os.environ["FUWAMADO_DATA_DIR"] = str((args.data or app_data_dir() / "server").expanduser().resolve())
    roots = tuple(dict.fromkeys(p.expanduser().resolve() for p in args.root))
    if wrong := [str(p) for p in roots if not p.is_dir()]:
        print(f"Not a folder: {', '.join(wrong)}", file=sys.stderr)
        return 2
    with socket.socket(socket.AF_INET6 if ":" in args.host else socket.AF_INET) as listener:
        if os.name != "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((args.host, 0 if args.managed else args.port))
        except OSError as exc:
            print(f"Port {args.port} cannot be used: {exc.strerror}", file=sys.stderr)
            return 2

        args.port = listener.getsockname()[1]
        with tempfile.TemporaryDirectory(prefix="fuwamado-web-") as assets:
            return serve(args, roots, listener, Path(assets))


def serve(args, roots, listener: socket.socket, assets: Path) -> int:
    from .. import bootstrap

    bootstrap.prepare_environment()
    bootstrap.prepare()
    import uvicorn

    token = sys.stdin.readline().strip() if args.managed else os.environ.get("FUWAMADO_TOKEN") or secrets.token_urlsafe(24)
    try:
        app = create(token, args.port, roots, args.max_upload * 1_000_000, assets)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    url = access_url(args.host, args.port, token)
    if not args.managed:
        print(f"\nFuwamado: {url}\nData:     {os.environ['FUWAMADO_DATA_DIR']}")
        if args.host not in LOCAL:
            print("Other computers can reach this. The connection is not encrypted: outside a trusted network put a "
                  "reverse proxy with HTTPS in front or use an SSH tunnel.")
        if args.lan and sys.stdout.isatty():
            import segno

            print("Scan on the same trusted network. Keep this link and QR code private.")
            segno.make_qr(url).terminal(compact=True)
        print("Ctrl+C ends it.\n", flush=True)
    server = uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port, ws="websockets-sansio", timeout_graceful_shutdown=8,
                                           log_level="warning", access_log=False))

    async def run() -> None:
        if args.managed:
            # A private inherited pipe. EOF also stops the listener if the desktop
            # process exits unexpectedly. Only the bound port goes to stdout.
            import threading

            def on_exit():
                sys.stdin.readline()
                server.should_exit = True

            threading.Thread(target=on_exit, daemon=True).start()
            serving = asyncio.create_task(server.serve(sockets=[listener]))
            while not server.started and not serving.done():
                await asyncio.sleep(0.04)
            if server.started:
                print(f"FUWAMADO_READY {args.port}", flush=True)
            await serving
            return
        if not args.no_open:
            asyncio.get_running_loop().call_later(1, webbrowser.open, url)
        await server.serve(sockets=[listener])

    try:
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop if os.name == "nt" else None) as runner:
            runner.run(run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
