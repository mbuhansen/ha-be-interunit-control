"""How long a balancing runs (12-24 h)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import UnitOfTime

from . import PilotEntry
from .entity import PilotEntity


async def async_setup_entry(hass, entry: PilotEntry, add) -> None:
    add([BalancingHours(entry.runtime_data)])


class BalancingHours(PilotEntity, NumberEntity):
    _attr_native_min_value = 12
    _attr_native_max_value = 24
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_mode = NumberMode.BOX

    def __init__(self, pilot) -> None:
        super().__init__(pilot, "balancing_hours")

    @property
    def native_value(self):
        return (self.d.get("settings") or {}).get("balancing_hours")

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.post("/api/settings", {"balancing_hours": float(value)})
