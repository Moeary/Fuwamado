"""The server's own addresses: downloads, folders sent from the browser and the interface's fonts."""
from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from anyio import open_file
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

from ..paths import ROOT, is_packaged, temp_dir
from ..ui.services import transfer

DOWNLOAD_VALID = 3600  # seconds
FONTS = ROOT / ("native" if is_packaged() else ".native") / "webfonts"
ICONS = Path(__file__).with_name("web")  # instead of those of Flet's client
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def client_assets(target: Path) -> None:
    """Only the standalone site is installable. A phone session has a temporary URL."""
    from flet_web import get_package_web_dir

    source = Path(get_package_web_dir())
    index = (source / "index.html").read_text(encoding="utf-8")
    # WebKit can request the manifest without credentials, even with use-credentials.
    index = index.replace('<link rel="manifest" href="manifest.json">', '<meta name="theme-color" content="#2B66AB">')
    (target / "index.html").write_text(index, encoding="utf-8")


@dataclass
class _Ticket:
    folder: Path
    arrived: asyncio.Future
    received: int = 0  # bytes
    files: int = 0


class Files:
    def __init__(self, max_bytes: int):
        self.max_bytes = max_bytes
        self._offers: dict[str, tuple[Path, float]] = {}
        self._tickets: dict[str, _Ticket] = {}

    # ── what transfer.py asks for ────────────────────────────────────────────

    def offer(self, path: Path) -> str:
        now = time.monotonic()
        for key in [k for k, (_p, until) in self._offers.items() if until < now]:
            old, _until = self._offers.pop(key)
            if old.is_relative_to(temp_dir() / "outgoing"):
                old.unlink(missing_ok=True)
        key = secrets.token_urlsafe(24)
        self._offers[key] = (path, now + DOWNLOAD_VALID)
        return f"/download/{key}"

    def open_ticket(self, key: str, folder: Path, arrived: asyncio.Future) -> None:
        self._tickets[key] = _Ticket(folder, arrived)

    def close_ticket(self, key: str) -> None:
        self._tickets.pop(key, None)

    # ── addresses ────────────────────────────────────────────────────────────

    async def download(self, key: str) -> FileResponse:
        path, until = self._offers.get(key, (None, 0.0))
        if path is None or until < time.monotonic() or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, filename=path.name, media_type="application/octet-stream", headers=_NO_STORE)

    async def send_page(self) -> HTMLResponse:
        return HTMLResponse((Path(__file__).with_name("send.html")).read_text(encoding="utf-8"), headers=_NO_STORE)

    def _ticket(self, key: str) -> _Ticket:
        ticket = self._tickets.get(key)
        if ticket is None or ticket.arrived.done():
            raise HTTPException(404)
        return ticket

    async def take(self, key: str, name: str, request: Request) -> Response:
        ticket = self._ticket(key)
        try:
            target = transfer.inside(ticket.folder, name)
        except ValueError as exc:
            raise HTTPException(400, "Not a usable file name") from exc
        await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
        async with await open_file(target, "wb") as stream:
            async for chunk in request.stream():
                ticket.received += len(chunk)
                if ticket.received > self.max_bytes:
                    raise HTTPException(413)
                await stream.write(chunk)
        ticket.files += 1
        return Response(status_code=204)

    async def finish(self, key: str) -> Response:
        ticket = self._ticket(key)
        ticket.arrived.set_result(ticket.files)
        return Response(status_code=204)

    async def font(self, name: str) -> FileResponse:
        path = (FONTS / name).resolve()
        if not path.is_relative_to(FONTS.resolve()) or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="font/woff2", headers={"Cache-Control": "public, max-age=31536000, immutable"})

    def add_to(self, app) -> None:
        """Before Flet's static files, which answer every other address."""
        flet_routes = list(app.router.routes)
        app.router.routes.clear()
        app.add_api_route("/download/{key}", self.download, methods=["GET"])
        app.add_api_route("/send", self.send_page, methods=["GET"])
        app.add_api_route("/send/{key}/{name:path}", self.take, methods=["PUT"], response_class=Response)
        app.add_api_route("/send/{key}", self.finish, methods=["POST"], response_class=Response)
        for family in ("notosanssc", "notosansjp", "notosanskr", "notosanssymbols", "notosanssymbols2"):
            app.add_api_route(f"/assets/fonts/{family}/{{rest:path}}", self._font_of(family), methods=["GET"])
        for icon in sorted(ICONS.rglob("*.png")):
            app.add_api_route(f"/{icon.relative_to(ICONS).as_posix()}", self._icon(icon), methods=["GET"])
        app.router.routes.extend(flet_routes)

    def _icon(self, path: Path):
        async def icon() -> FileResponse:
            return FileResponse(path, media_type="image/png")

        return icon

    def _font_of(self, family: str):
        async def font(rest: str) -> FileResponse:
            return await self.font(f"{family}/{rest}")

        return font
