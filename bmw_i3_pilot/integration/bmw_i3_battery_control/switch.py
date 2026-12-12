"""Auto balancing: let the pilot start balancings and the rejoin assist itself. Off by default."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity

from . import PilotEntry
from .entity import PilotEntity


async def async_setup_entry(hass, entry: PilotEntry, add) -> None:
    add([AutoBalancing(entry.runtime_data)])


class AutoBalancing(PilotEntity, SwitchEntity):
    def __init__(self, pilot) -> None:
        super().__init__(pilot, "auto_balancing")

    @property
    def is_on(self) -> bool:
        return bool((self.d.get("settings") or {}).get("auto_balancing"))

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.post("/api/settings", {"auto_balancing": True})

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.post("/api/settings", {"auto_balancing": False})
