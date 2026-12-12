"""Auto balancing (the pilot starts balancings and the rejoin assist itself) and the charge taper. Both off by default."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity

from . import PilotEntry
from .entity import PackEntity, PilotEntity, add_packs


async def async_setup_entry(hass, entry: PilotEntry, add) -> None:
    pilot = entry.runtime_data
    add([AutoBalancing(pilot), ChargeTaper(pilot)])
    entry.async_on_unload(
        add_packs(pilot, add, lambda pl, pack: [PackFlag(pl, "auto_allowed", pack), PackFlag(pl, "balance_next", pack)])
    )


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


class PackFlag(PackEntity, SwitchEntity):
    """Per pack: may auto balancing pick it, and balance it once the next charge stops (auto or not)."""

    def __init__(self, pilot, flag: str, pack) -> None:
        super().__init__(pilot, flag, pack)
        self.flag = flag

    @property
    def available(self) -> bool:
        return super().available and self.pack.get("can_balance", True) is not False

    @property
    def is_on(self) -> bool:
        return bool(self.pack.get(self.flag))

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.post("/api/packs", {"topic": self.topic, self.flag: True})

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.post("/api/packs", {"topic": self.topic, self.flag: False})
