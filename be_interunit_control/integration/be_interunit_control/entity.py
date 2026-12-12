"""The devices: "BE Interunit Control" for the system, and one device per pack under it."""

from __future__ import annotations

from typing import Any, Callable

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import DOMAIN, Pilot

SYSTEM_DEVICE = DeviceInfo(
    identifiers={(DOMAIN, "pilot")},
    name="BE Interunit Control",
    manufacturer="BE Interunit Control",
    entry_type=DeviceEntryType.SERVICE,
)


class PilotEntity(CoordinatorEntity[Pilot]):
    _attr_has_entity_name = True

    def __init__(self, pilot: Pilot, key: str) -> None:
        super().__init__(pilot)
        self._attr_translation_key = key
        self._attr_unique_id = f"{DOMAIN}_{key}"
        self._attr_device_info = SYSTEM_DEVICE

    @property
    def d(self) -> dict[str, Any]:
        return self.coordinator.data or {}

    @property
    def system(self) -> dict[str, Any]:
        return self.d.get("system") or {}


class PackEntity(CoordinatorEntity[Pilot]):
    _attr_has_entity_name = True

    def __init__(self, pilot: Pilot, key: str, pack: dict[str, Any]) -> None:
        super().__init__(pilot)
        self.topic = pack["topic"]
        self._attr_translation_key = f"pack_{key}"
        self._attr_unique_id = f"{DOMAIN}_{self.topic}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.topic)},
            name=pack.get("name") or self.topic,
            manufacturer="Battery-Emulator",
            model="BMW i3 pack",
            sw_version=pack.get("software_version"),
            via_device=(DOMAIN, "pilot"),
        )

    @property
    def pack(self) -> dict[str, Any]:
        return next((p for p in self.coordinator.packs() if p.get("topic") == self.topic), {})

    @property
    def available(self) -> bool:
        return super().available and bool(self.pack)


def add_packs(pilot: Pilot, add: Callable, make: Callable[[Pilot, dict[str, Any]], list]) -> Callable[[], None]:
    """Add a pack's entities now, and for every pack that shows up later (pack 4-6)."""
    known: set[str] = set()

    @callback
    def check() -> None:
        new = []
        for pack in pilot.packs():
            topic = pack.get("topic")
            if topic and topic not in known:
                known.add(topic)
                new += make(pilot, pack)
        if new:
            add(new)

    check()
    return pilot.async_add_listener(check)
