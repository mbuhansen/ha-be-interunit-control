"""Home Assistant's REST API: the price and Predbat forecasts in, notifications out. Inside the add-on the Supervisor token is used;
standalone, HA_URL and HA_TOKEN (a long-lived access token)."""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)
OPTIONS_FILE = "/data/options.json"


class HomeAssistant:
    def __init__(self, session: aiohttp.ClientSession, url: str, token: str) -> None:
        self.session = session
        self.url = url.rstrip("/")
        self.token = token
        self._call_status: dict[str, int] = {}

    @classmethod
    def from_env(cls, session: aiohttp.ClientSession) -> "HomeAssistant | None":
        if token := os.environ.get("SUPERVISOR_TOKEN"):
            return cls(session, "http://supervisor/core", token)
        url, token = os.environ.get("HA_URL"), os.environ.get("HA_TOKEN")
        if url and token:
            return cls(session, url, token)
        return None

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    async def get_state(self, entity_id: str) -> dict[str, Any] | None:
        if not entity_id:
            return None
        try:
            async with self.session.get(
                f"{self.url}/api/states/{entity_id}", headers=self._headers, timeout=aiohttp.ClientTimeout(total=15)
            ) as r:
                if r.status != 200:
                    return None
                data = await r.json()
                return data if isinstance(data, dict) else None
        except (aiohttp.ClientError, TimeoutError, ValueError):
            _LOGGER.debug("Could not read %s", entity_id, exc_info=True)
            return None

    async def call(self, domain: str, service: str, data: dict[str, Any]) -> bool:
        """Call a Home Assistant service. True when it was accepted."""
        try:
            async with self.session.post(
                f"{self.url}/api/services/{domain}/{service}",
                headers=self._headers,
                json=data,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r:
                if r.status >= 400:
                    _LOGGER.warning("%s.%s not accepted (%s)", domain, service, r.status)
                    return False
                return True
        except (aiohttp.ClientError, TimeoutError):
            _LOGGER.warning("%s.%s failed", domain, service, exc_info=True)
            return False

    async def call_response(self, domain: str, service: str, data: dict[str, Any]) -> dict[str, Any] | None:
        """Call a service that returns data (?return_response). The response, or None."""
        try:
            async with self.session.post(
                f"{self.url}/api/services/{domain}/{service}?return_response",
                headers=self._headers,
                json=data,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r:
                if r.status != 200:
                    text = (await r.text())[:200]
                    self._log_once(f"{domain}.{service}", r.status, f"{domain}.{service} gave {r.status}: {text}")
                    return None
                body = await r.json()
                self._log_once(f"{domain}.{service}", 200, None)
                response = body.get("service_response") if isinstance(body, dict) else None
                return response if isinstance(response, dict) else None
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            self._log_once(f"{domain}.{service}", -1, f"{domain}.{service} failed: {err!r}")
            return None

    def _log_once(self, key: str, status: int, message: str | None) -> None:
        """A warning when a call starts failing (or fails in a new way), not every 5 minutes."""
        if self._call_status.get(key) != status and message:
            _LOGGER.warning("%s", message)
        self._call_status[key] = status

    async def notify(self, title: str, message: str, notification_id: str | None = None) -> None:
        # one notification per kind: a later alert of another kind must not replace this one
        notification_id = notification_id or "be_interunit_control_" + "".join(c if c.isalnum() else "_" for c in title.lower())
        try:
            async with self.session.post(
                f"{self.url}/api/services/persistent_notification/create",
                headers=self._headers,
                json={"title": title, "message": message, "notification_id": notification_id},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r:
                if r.status >= 400:
                    _LOGGER.info("Notification not accepted (%s)", r.status)
        except (aiohttp.ClientError, TimeoutError):
            _LOGGER.debug("Notification failed", exc_info=True)


async def mqtt_settings(session: aiohttp.ClientSession) -> dict[str, Any] | None:
    """The broker: the add-on options (mqtt_host ...), the Supervisor (the Mosquitto add-on), or
    MQTT_HOST/MQTT_PORT/MQTT_USER/MQTT_PASS for standalone Docker."""
    try:
        with open(OPTIONS_FILE, encoding="utf-8") as f:
            options = json.load(f)
    except (OSError, ValueError):
        options = {}
    if isinstance(options, dict) and options.get("mqtt_host"):
        return {
            "host": str(options["mqtt_host"]),
            "port": int(options.get("mqtt_port") or 1883),
            "username": options.get("mqtt_user") or None,
            "password": options.get("mqtt_password") or None,
        }
    if token := os.environ.get("SUPERVISOR_TOKEN"):
        try:
            async with session.get(
                "http://supervisor/services/mqtt",
                headers={"Authorization": f"Bearer {token}"},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r:
                if r.status == 200:
                    data = (await r.json()).get("data") or {}
                    if data.get("host"):
                        return {
                            "host": data["host"],
                            "port": int(data.get("port", 1883)),
                            "username": data.get("username"),
                            "password": data.get("password"),
                        }
        except (aiohttp.ClientError, TimeoutError, ValueError):
            _LOGGER.warning("Could not get the MQTT broker from the Supervisor", exc_info=True)
    if host := os.environ.get("MQTT_HOST"):
        return {
            "host": host,
            "port": int(os.environ.get("MQTT_PORT", "1883")),
            "username": os.environ.get("MQTT_USER") or None,
            "password": os.environ.get("MQTT_PASS") or None,
        }
    return None
