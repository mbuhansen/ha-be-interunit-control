"""The MQTT connection: listens to every Battery-Emulator and sends its commands. Reconnects on its own."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

import aiomqtt

_LOGGER = logging.getLogger(__name__)

# One emulator publishes <host>/info, <host>/info_multi (several packs on one board), <host>/status (LWT, retained)
# <host>/events and, when "send all cell voltages" is on, <host>/spec_data. The host part is the hostname, one level.
TOPICS = ["+/info", "+/info_multi", "+/status", "+/events", "+/spec_data"]


class MqttLink:
    def __init__(self, settings: dict[str, Any], on_message: Callable[[str, bytes], None]) -> None:
        self.settings = settings
        self.on_message = on_message
        self.client: aiomqtt.Client | None = None
        self.connected = False
        self._lock = asyncio.Lock()

    async def run(self) -> None:
        delay = 5
        while True:
            try:
                async with aiomqtt.Client(
                    hostname=self.settings["host"],
                    port=self.settings["port"],
                    username=self.settings.get("username"),
                    password=self.settings.get("password"),
                    identifier="be-interunit-control",
                    keepalive=30,
                ) as client:
                    self.client = client
                    self.connected = True
                    delay = 5
                    _LOGGER.info("MQTT connected to %s:%s", self.settings["host"], self.settings["port"])
                    for topic in TOPICS:
                        await client.subscribe(topic, qos=1)
                    async for message in client.messages:
                        try:
                            self.on_message(str(message.topic), bytes(message.payload or b""))
                        except Exception:  # noqa: BLE001 - one bad message must not take the link down
                            _LOGGER.exception("Handling %s failed", message.topic)
            except asyncio.CancelledError:
                raise
            except aiomqtt.MqttError as err:
                _LOGGER.warning("MQTT connection lost (%s), retrying in %s s", err, delay)
            finally:
                self.connected = False
                self.client = None
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    async def publish(self, topic: str, payload: str) -> bool:
        """Send one command (QoS 1, not retained). False when it could not go out."""
        async with self._lock:
            client = self.client
            if client is None or not self.connected:
                return False
            try:
                await client.publish(topic, payload, qos=1, retain=False)
                return True
            except aiomqtt.MqttError:
                _LOGGER.warning("Publishing to %s failed", topic, exc_info=True)
                return False
