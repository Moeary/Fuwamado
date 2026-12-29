"""Only the owner gets in: every request needs the token the server printed when it started.

The app reads and writes files for whoever uses it, so there is no page
without the token, not even on this computer: other users and web pages in
the same browser can reach a local port as well.
"""
from __future__ import annotations

import hmac
import html
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs, quote_from_bytes, unquote, urlsplit

MIN_TOKEN = 16
_SAFE = ("GET", "HEAD", "OPTIONS")
_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><link rel="icon" href="data:,"><title>Fuwamado</title>
<style>:root{{color-scheme:light dark;font:16px/1.6 system-ui,sans-serif}}body{{display:grid;place-items:center;min-height:90vh}}
input,button{{font:inherit;padding:.4rem .8rem}}</style></head><body><form method="post" action="/login"><p>{text}</p>
<input name="token" type="password" autocomplete="current-password" autofocus required> <button>OK</button></form></body></html>"""
_ASK = "请输入服务器启动时显示的令牌 · Enter the token the server printed · サーバー起動時に表示されたトークンを入力"
_WRONG = "令牌不正确 · Wrong token · トークンが違います"
_FORM_LIMIT = 4096


class Guard:
    """ASGI middleware around the whole application."""

    def __init__(self, app, token: str, port: int):
        if len(token) < MIN_TOKEN:
            raise ValueError(f"The token needs at least {MIN_TOKEN} characters")
        self.app = app
        self._token = token.encode()
        self.cookie = f"fuwamado-{port}"  # cookies do not tell ports apart

    def _right(self, token: str) -> bool:
        return hmac.compare_digest(token.encode("utf-8", "surrogateescape"), self._token)

    def _known(self, headers: dict[str, str]) -> bool:
        try:
            morsel = SimpleCookie(headers.get("cookie", "")).get(self.cookie)
        except CookieError:
            return False
        return morsel is not None and self._right(unquote(morsel.value))

    @staticmethod
    def _own_origin(headers: dict[str, str]) -> bool:
        """A page of another site, or of another port of this computer, may not act with the cookie."""
        origin = headers.get("origin")
        if origin is None:
            return True
        try:
            parsed = urlsplit(origin)
        except ValueError:
            return False
        return parsed.scheme in ("http", "https") and bool(parsed.netloc) and parsed.netloc == headers.get("host")

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if scope["type"] == "websocket":
            if self._known(headers) and headers.get("origin") and self._own_origin(headers):
                await self.app(scope, receive, send)
            else:
                await receive()
                await send({"type": "websocket.close", "code": 1008})
            return
        if scope["method"] not in _SAFE and not self._own_origin(headers):
            await _answer(send, 403, "Another site asked for this")
            return
        if scope["method"] == "POST" and scope["path"] == "/login":
            await self._enter(scope, send, await _form_token(receive))
            return
        token = parse_qs(scope.get("query_string", b"").decode("latin-1")).get("token", [""])[0]
        if token and scope["method"] == "GET" and scope["path"] == "/":
            await self._enter(scope, send, token)
        elif self._known(headers):
            await self.app(scope, receive, send)
        else:
            await _answer(send, 401, _PAGE.format(text=html.escape(_ASK)))

    async def _enter(self, scope, send, token: str) -> None:
        if not self._right(token):
            await _answer(send, 401, _PAGE.format(text=html.escape(_WRONG)))
            return
        secure = "; Secure" if scope.get("scheme") == "https" else ""
        cookie = f"{self.cookie}={quote_from_bytes(self._token, safe='')}; Path=/; HttpOnly; SameSite=Strict; Max-Age=2592000{secure}"
        # Not a redirect status: after a link from elsewhere the browser would keep the strict cookie back.
        await _answer(send, 200, '<!DOCTYPE html><meta charset="utf-8"><link rel="icon" href="data:,"><meta http-equiv="refresh" content="0;url=/"><title>Fuwamado</title>',
                      (b"set-cookie", cookie.encode("latin-1")))


async def _form_token(receive) -> str:
    body = b""
    while len(body) <= _FORM_LIMIT:
        message = await receive()
        body += message.get("body", b"")
        if not message.get("more_body"):
            return parse_qs(body.decode("utf-8", "replace")).get("token", [""])[0]
    return ""


async def _answer(send, status: int, text: str, *more: tuple[bytes, bytes]) -> None:
    body = text.encode()
    # With no-referrer a browser can submit the login form with Origin: null.
    # Send just the origin on the form, never the path or a token in the query.
    policy = b"strict-origin" if status == 401 else b"no-referrer"
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"text/html; charset=utf-8"), (b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store"),
        (b"referrer-policy", policy), (b"x-content-type-options", b"nosniff"), *more]})
    await send({"type": "http.response.body", "body": body})
