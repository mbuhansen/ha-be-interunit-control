"""Auto balancing (the pilot starts balancings and the rejoin assist itself) and the charge taper. Both off by default."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity

from . import PilotEntry
from .entity import PilotEntity


async def async_setup_entry(hass, entry: PilotEntry, add) -> None:
    add([AutoBalancing(entry.runtime_data), ChargeTaper(entry.runtime_data)])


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


class ChargeTaper(PilotEntity, SwitchEntity):
    """Near full: lower the inverter's charge rate while one pack is ahead of the others."""

    def __init__(self, pilot) -> None:
        super().__init__(pilot, "charge_taper")

    @property
    def is_on(self) -> bool:
        return bool((self.d.get("settings") or {}).get("taper_enabled"))

    @property
    def extra_state_attributes(self) -> dict:
        return dict(self.d.get("taper") or {})

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.post("/api/settings", {"taper_enabled": True})

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.post("/api/settings", {"taper_enabled": False})
