import asyncio
import hashlib
import re
import time

import aiohttp
from aiohttp import web

from be_interunit_control.engine import Engine
from be_interunit_control.store import Store
from be_interunit_control.web import FRONTEND, index_html, make_app


def test_the_page_asks_for_the_current_files():
    html = index_html()
    for name in ("app.js", "style.css"):
        digest = hashlib.sha1((FRONTEND / name).read_bytes()).hexdigest()[:10]
        assert f'"static/{name}?v={digest}"' in html  # a new file is a new address: no stale copy in the browser
    assert not re.search(r'"static/(app\.js|style\.css)"', html)


def test_every_text_the_page_uses_is_there_in_both_languages():
    js = (FRONTEND / "app.js").read_text(encoding="utf-8")
    for key in ("above_min", "counted_kwh", "ctrl_cmp", "bms_cmp", "info_stored", "info_ctrl", "info_diff", "info_counted"):
        assert len(re.findall(rf'\b{key}: "', js)) == 2, key
    assert "inv_min" not in js and "info_bms" not in js


def test_an_open_page_does_not_hold_up_the_stop(tmp_path):
    async def go():
        engine = Engine(Store(tmp_path))
        runner = web.AppRunner(make_app(engine), shutdown_timeout=3.0)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())  # aiodns refuses Windows' default loop
        async with aiohttp.ClientSession(connector=connector) as session:
            # One page that answers the goodbye, and one that never reads again (a sleeping phone)
            awake = await session.ws_connect(f"http://127.0.0.1:{port}/api/ws")
            await session.ws_connect(f"http://127.0.0.1:{port}/api/ws")
            await awake.receive()
            reader = asyncio.ensure_future(awake.receive())
            start = time.monotonic()
            await runner.cleanup()
            took = time.monotonic() - start
            assert (await reader).type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED)
        return took

    assert asyncio.run(go()) < 2.5  # without the goodbye it waits out the shutdown timeout twice
