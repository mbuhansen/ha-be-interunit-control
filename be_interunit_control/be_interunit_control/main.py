"""Start: MQTT, the engine loop, the web UI and the companion integration."""

from __future__ import annotations

import asyncio
import logging
import os
import signal

import aiohttp
from aiohttp import web

from . import VERSION, companion
from .engine import Engine
from .ha import HomeAssistant, mqtt_settings
from .mqtt_io import MqttLink
from .store import Store
from .web import make_app

_LOGGER = logging.getLogger("be_interunit_control")
TICK_S = 5.0


async def _loop(engine: Engine) -> None:
    while True:
        try:
            await engine.tick()
            await engine.flush_notes()
        except Exception:  # noqa: BLE001 - the loop must keep running
            _LOGGER.exception("Tick failed")
        await asyncio.sleep(TICK_S)


async def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _LOGGER.info("BE Interunit Control %s starting", VERSION)
    store = Store(os.environ.get("DATA_DIR", "/data"))
    engine = Engine(store)

    async with aiohttp.ClientSession() as session:
        ha = HomeAssistant.from_env(session)
        if ha:
            engine.ha_get = ha.get_state
            engine.notifier = ha.notify
            engine.ha_call = ha.call
            engine.ha_service = ha.call_response
        else:
            _LOGGER.warning("No Home Assistant API (set HA_URL and HA_TOKEN): no price forecast, no notifications")

        broker = await mqtt_settings(session)
        tasks: list[asyncio.Task] = []
        if broker:
            link = MqttLink(broker, engine.on_mqtt)
            engine.publisher = link.publish
            engine.mqtt_connected = lambda: link.connected
            tasks.append(asyncio.create_task(link.run()))
        else:
            _LOGGER.error("No MQTT broker: install the Mosquitto add-on, or set MQTT_HOST")

        if companion.install():
            engine.log("companion integration installed or updated - restart Home Assistant to load it")
        await companion.announce(session)

        runner = web.AppRunner(make_app(engine), access_log=None, shutdown_timeout=3.0)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT", 8099))).start()
        tasks.append(asyncio.create_task(_loop(engine)))

        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, stop.set)
            except NotImplementedError:
                pass
        await stop.wait()
        _LOGGER.info("Stopping")
        for task in tasks:
            task.cancel()
        engine.save()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
