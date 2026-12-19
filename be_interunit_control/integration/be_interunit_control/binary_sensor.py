"""A pack is out (its capacity is missing), and per pack: a balancing is recommended."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from . import PilotEntry
from .entity import PackEntity, PilotEntity, add_packs


async def async_setup_entry(hass, entry: PilotEntry, add) -> None:
    pilot = entry.runtime_data
    add([PackOut(pilot)])
    entry.async_on_unload(add_packs(pilot, add, lambda pl, pack: [Recommended(pl, pack)]))


class PackOut(PilotEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, pilot) -> None:
        super().__init__(pilot, "pack_out")

    @property
    def is_on(self) -> bool:
        # A pack that is held (a short drop-out, a balancing the pilot started) is still out, only still counted
        return bool(self.system.get("packs_out") or self.system.get("packs_held"))

    @property
    def extra_state_attributes(self):
        return {
            "packs": self.system.get("packs_out") or [],
            "held": self.system.get("packs_held") or [],
            "missing_kwh": self.system.get("capacity_missing_kwh"),
        }


class Recommended(PackEntity, BinarySensorEntity):
    def __init__(self, pilot, pack) -> None:
        super().__init__(pilot, "balancing_recommended", pack)

    @property
    def is_on(self) -> bool:
        plan = self.coordinator.data.get("plan") if self.coordinator.data else None
        return bool(plan and plan.get("pack") == self.topic and plan.get("window"))

    @property
    def extra_state_attributes(self):
        plan = (self.coordinator.data or {}).get("plan") or {}
        if plan.get("pack") != self.topic:
            return None
        return {"window": plan.get("window"), "reason": plan.get("reason"), "blocked": plan.get("blocked")}
