"""Buttons: start/stop balancing per pack, rejoin assist and abort all. The add-on checks every press (one pack at a
time, all others in) and refuses with a reason."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity

from . import PilotEntry
from .entity import PackEntity, PilotEntity, add_packs


async def async_setup_entry(hass, entry: PilotEntry, add) -> None:
    pilot = entry.runtime_data
    add([SystemButton(pilot, "rejoin_assist"), SystemButton(pilot, "abort_all")])
    entry.async_on_unload(
        add_packs(pilot, add, lambda pl, pack: [PackButton(pl, "start_balancing", pack), PackButton(pl, "stop_balancing", pack)])
    )


class SystemButton(PilotEntity, ButtonEntity):
    def __init__(self, pilot, action: str) -> None:
        super().__init__(pilot, action)
        self.action = action

    async def async_press(self) -> None:
        await self.coordinator.post("/api/action", {"action": self.action})


class PackButton(PackEntity, ButtonEntity):
    def __init__(self, pilot, action: str, pack) -> None:
        super().__init__(pilot, action, pack)
        self.action = action

    @property
    def available(self) -> bool:
        # a battery type that cannot be told to balance has no use for these buttons
        return super().available and self.pack.get("can_balance", True) is not False

    async def async_press(self) -> None:
        await self.coordinator.post("/api/action", {"action": self.action, "pack": self.topic})
