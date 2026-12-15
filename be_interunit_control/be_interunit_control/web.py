"""The web UI (Home Assistant ingress panel) and the small API the companion integration uses.

Inside the add-on only Home Assistant may talk to it: requests from the Supervisor network (ingress and HA Core)."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import os
from pathlib import Path
from typing import Any

from aiohttp import WSCloseCode, WSMsgType, web

from .engine import Engine

_LOGGER = logging.getLogger(__name__)
CLOSE_S = 2.0  # stopping: an open page gets this long to say goodbye
FRONTEND = Path(__file__).parent / "frontend"
# Home Assistant Core (the companion integration) and the Supervisor (ingress); other add-ons are not let in
TRUSTED = {ipaddress.ip_address("172.30.32.1"), ipaddress.ip_address("172.30.32.2")}


def _allowed(request: web.Request) -> bool:
    if not os.environ.get("SUPERVISOR_TOKEN"):
        return True  # standalone Docker: the user decides who reaches the port
    try:
        ip = ipaddress.ip_address(request.remote or "")
    except ValueError:
        return False
    return ip.is_loopback or ip in TRUSTED


@web.middleware
async def guard(request: web.Request, handler):  # type: ignore[no-untyped-def]
    if not _allowed(request):
        raise web.HTTPForbidden(text="Only Home Assistant may use this")
    return await handler(request)


def index_html() -> str:
    """index.html with ?v=<a hash of the file> on app.js and style.css. The page itself is sent with no-cache, so a
    browser sees the new address after an update and fetches the files again, also inside the ingress frame, where a
    reload of Home Assistant's own page (Ctrl+F5) does not reach them."""
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    for name in ("app.js", "style.css"):
        digest = hashlib.sha1((FRONTEND / name).read_bytes()).hexdigest()[:10]
        html = html.replace(f'"static/{name}"', f'"static/{name}?v={digest}"')
    return html


def _json(data: Any, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, dumps=lambda d: json.dumps(d, default=str))


def make_app(engine: Engine) -> web.Application:
    app = web.Application(middlewares=[guard])
    sockets: set[web.WebSocketResponse] = set()
    background: set[asyncio.Future] = set()

    page = index_html()  # the files do not change while the add-on runs

    async def index(_: web.Request) -> web.StreamResponse:
        return web.Response(text=page, content_type="text/html", headers={"Cache-Control": "no-cache"})

    async def state(_: web.Request) -> web.Response:
        return _json(engine.snapshot())

    async def history(request: web.Request) -> web.Response:
        return _json({"rows": engine.history_of(request.query.get("pack", ""))})

    async def action(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except ValueError:
            return _json({"error": "bad request"}, 400)
        if not isinstance(body, dict):
            return _json({"error": "bad request"}, 400)
        error = engine.action(str(body.get("action", "")), body.get("pack"))
        # send what was queued without waiting for the next round, but do not make the caller wait for Predbat
        task = asyncio.ensure_future(engine.tick())
        background.add(task)
        task.add_done_callback(background.discard)
        return _json({"ok": error is None, "error": error}, 200 if error is None else 409)

    async def settings(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except ValueError:
            return _json({"error": "bad request"}, 400)
        if not isinstance(body, dict):
            return _json({"error": "bad request"}, 400)
        errors = engine.update_settings(body)
        engine.save()
        return _json({"ok": not errors, "errors": errors}, 200 if not errors else 400)

    async def packs(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except ValueError:
            return _json({"error": "bad request"}, 400)
        if not isinstance(body, dict):
            return _json({"error": "bad request"}, 400)
        error = engine.set_pack(
            str(body.get("topic", "")),
            body.get("name"),
            body.get("role"),
            body.get("controller"),
            body.get("profile"),
            body.get("auto_allowed"),
            body.get("balance_next"),
        )
        engine.save()
        return _json({"ok": error is None, "error": error}, 200 if error is None else 400)

    async def ws(request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse(heartbeat=30)
        await socket.prepare(request)
        sockets.add(socket)
        try:
            await socket.send_str(json.dumps(engine.snapshot(), default=str))
            async for msg in socket:
                if msg.type == WSMsgType.ERROR:
                    break
        finally:
            sockets.discard(socket)
        return socket

    def push() -> None:
        if not sockets:
            return
        text = json.dumps(engine.snapshot(), default=str)
        for socket in list(sockets):
            if not socket.closed:
                asyncio.ensure_future(_send(socket, text))

    async def _send(socket: web.WebSocketResponse, text: str) -> None:
        try:
            await socket.send_str(text)
        except (ConnectionError, RuntimeError):
            sockets.discard(socket)  # the browser went away mid-send

    async def close_sockets(_: web.Application) -> None:
        """Stopping: an open page would otherwise keep the server up until the Supervisor kills the add-on (10 s)."""
        if sockets:
            closing = [asyncio.ensure_future(s.close(code=WSCloseCode.GOING_AWAY)) for s in list(sockets)]
            _, late = await asyncio.wait(closing, timeout=CLOSE_S)
            for task in late:
                task.cancel()

    app.on_shutdown.append(close_sockets)
    engine.listeners.append(push)

    app.router.add_get("/", index)
    app.router.add_get("/api/state", state)
    app.router.add_get("/api/history", history)
    app.router.add_post("/api/action", action)
    app.router.add_post("/api/settings", settings)
    app.router.add_post("/api/packs", packs)
    app.router.add_get("/api/ws", ws)
    app.router.add_static("/static/", FRONTEND, show_index=False)
    return app
