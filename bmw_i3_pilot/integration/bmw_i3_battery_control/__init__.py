"""BMW i3 Battery Pilot in Home Assistant: the add-on's main figures and buttons as one device (the add-on does the
thinking; this only reads /api/state and posts /api/action)."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

_LOGGER = logging.getLogger(__name__)
DOMAIN = "bmw_i3_battery_control"
PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.NUMBER, Platform.SENSOR, Platform.SWITCH]


class Pilot(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=timedelta(seconds=10), config_entry=entry)
        self.url = entry.data["url"].rstrip("/")
        self.session = async_get_clientsession(hass)

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            async with self.session.get(f"{self.url}/api/state", timeout=aiohttp.ClientTimeout(total=10)) as r:
                r.raise_for_status()
                return await r.json()
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise UpdateFailed(f"BMW i3 Battery Pilot is not answering: {err}") from err

    async def post(self, path: str, body: dict[str, Any]) -> None:
        try:
            async with self.session.post(f"{self.url}{path}", json=body, timeout=aiohttp.ClientTimeout(total=15)) as r:
                data = await r.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise HomeAssistantError(f"BMW i3 Battery Pilot is not answering: {err}") from err
        if not data.get("ok"):
            raise HomeAssistantError(data.get("error") or "; ".join(data.get("errors") or []) or "refused")
        await self.async_request_refresh()

    def packs(self) -> list[dict[str, Any]]:
        return (self.data or {}).get("packs") or []


type PilotEntry = ConfigEntry[Pilot]


async def async_setup_entry(hass: HomeAssistant, entry: PilotEntry) -> bool:
    pilot = Pilot(hass, entry)
    await pilot.async_config_entry_first_refresh()
    entry.runtime_data = pilot
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PilotEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
