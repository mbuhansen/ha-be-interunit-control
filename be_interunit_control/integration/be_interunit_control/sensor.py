"""The figures: stored energy and capacity for Predbat, and per pack what the pilot knows about it."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, UnitOfElectricPotential, UnitOfEnergy

from . import PilotEntry
from .entity import PackEntity, PilotEntity, add_packs


def _ts(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


@dataclass(frozen=True)
class Spec:
    key: str
    value: Callable[[dict[str, Any]], Any]
    unit: str | None = None
    device_class: SensorDeviceClass | None = None
    state_class: SensorStateClass | None = None
    precision: int | None = None
    options: list[str] | None = None
    attrs: Callable[[dict[str, Any]], dict[str, Any]] | None = None


KWH = dict(unit=UnitOfEnergy.KILO_WATT_HOUR, device_class=SensorDeviceClass.ENERGY_STORAGE, state_class=SensorStateClass.MEASUREMENT, precision=2)
DIFF = dict(unit=UnitOfEnergy.KILO_WATT_HOUR, state_class=SensorStateClass.MEASUREMENT, precision=2)  # may be negative


def _next_balancing(d: dict[str, Any]) -> datetime | None:
    plan = d.get("plan") or {}
    window = plan.get("window") or {}
    return _ts(window.get("start"))


def _balancing_active(d: dict[str, Any]) -> str:
    session = d.get("session")
    return session.get("name") if session else "none"


SYSTEM = [
    Spec("stored_energy", lambda d: (d.get("system") or {}).get("stored_kwh"), **KWH,
         attrs=lambda d: {k: (d.get("system") or {}).get(k) for k in ("stored_soc", "stored_usable_kwh", "reserve_kwh")}),
    Spec("stored_energy_bms", lambda d: (d.get("system") or {}).get("stored_bms_kwh"), **KWH,
         attrs=lambda d: {
             "stored_soc": (d.get("system") or {}).get("stored_bms_soc"),
             "stored_usable_kwh": (d.get("system") or {}).get("stored_bms_usable_kwh"),
             "reserve_kwh": (d.get("system") or {}).get("reserve_kwh"),
             "difference_to_counted_kwh": (d.get("system") or {}).get("stored_bms_diff_kwh"),
             "packs": {p.get("name"): p.get("bms_smooth_kwh") for p in d.get("packs") or [] if p.get("role") == "pack"},
         }),
    Spec("stored_soc", lambda d: (d.get("system") or {}).get("stored_soc"), PERCENTAGE, SensorDeviceClass.BATTERY,
         SensorStateClass.MEASUREMENT, 1),
    Spec("usable_capacity_online", lambda d: (d.get("system") or {}).get("capacity_online_kwh"), **KWH,
         attrs=lambda d: {k: (d.get("system") or {}).get(k) for k in ("usable_online_kwh", "reserve_kwh")}),
    Spec("bms_difference", lambda d: (d.get("system") or {}).get("bms_diff_kwh"), **DIFF,
         attrs=lambda d: {k: (d.get("system") or {}).get(k) for k in ("bms_kwh", "controller_kwh", "controller_diff_kwh")}),
    Spec("usable_capacity_total", lambda d: (d.get("system") or {}).get("capacity_total_kwh"), **KWH),
    Spec("capacity_missing", lambda d: (d.get("system") or {}).get("capacity_missing_kwh"), **KWH,
         attrs=lambda d: {k: (d.get("system") or {}).get(k) or [] for k in ("packs_out", "packs_held")}),
    Spec("balancing_active", _balancing_active,
         attrs=lambda d: {k: v for k, v in (d.get("session") or {}).items() if k in ("start", "planned_end", "by", "confirmed")}),
    Spec("next_balancing", _next_balancing, device_class=SensorDeviceClass.TIMESTAMP,
         attrs=lambda d: {"pack": (d.get("plan") or {}).get("name"), "need": (d.get("plan") or {}).get("level"),
                          "reason": (d.get("plan") or {}).get("reason"), "deadline": (lambda x: x.isoformat() if x else None)(_ts((d.get("plan") or {}).get("deadline"))),
                          **((d.get("plan") or {}).get("window") or {})}),
]

PACK = [
    Spec("usable_capacity", lambda p: p.get("capacity_kwh"), **KWH, attrs=lambda p: {
        "source": p.get("capacity_source"), "measured_at": p.get("capacity_measured_at"),
        "bms_estimate_kwh": p.get("bms_capacity_kwh"), "learned_kwh": p.get("learned_capacity_kwh")}),
    Spec("stored_energy", lambda p: p.get("energy_kwh"), **KWH, attrs=lambda p: {"anchor": p.get("energy_anchor"), "above_minimum_kwh": p.get("energy_usable_kwh")}),
    Spec("bms_difference", lambda p: p.get("bms_diff_kwh"), **DIFF, attrs=lambda p: {"bms_kwh": p.get("bms_energy_kwh")}),
    Spec("soc", lambda p: p.get("soc"), PERCENTAGE, SensorDeviceClass.BATTERY, SensorStateClass.MEASUREMENT, 1),
    Spec("delta_at_full", lambda p: p.get("delta_at_full_mv"), UnitOfElectricPotential.MILLIVOLT, SensorDeviceClass.VOLTAGE,
         SensorStateClass.MEASUREMENT, 0, attrs=lambda p: {"history": p.get("delta_daily") or []}),
    Spec("balancing_need", lambda p: p.get("need"), device_class=SensorDeviceClass.ENUM, options=["ok", "watch", "needed"],
         attrs=lambda p: {
             "reason": p.get("need_reason"),
             "recommended_hours": (p.get("recommended_hours") or {}).get("hours"),
             "rate_mv_per_hour": (p.get("recommended_hours") or {}).get("rate_mv_h"),
             "rate_is_minimum": (p.get("recommended_hours") or {}).get("rate_is_minimum"),
         }),
    Spec("status", lambda p: p.get("status"), device_class=SensorDeviceClass.ENUM,
         options=["online", "offline", "balancing", "fault", "paused", "waiting_to_reconnect"]),
    Spec("voltage_gap", lambda p: p.get("voltage_gap"), UnitOfElectricPotential.VOLT, SensorDeviceClass.VOLTAGE,
         SensorStateClass.MEASUREMENT, 1),
    Spec("last_balanced", lambda p: _ts(p.get("last_balanced")), device_class=SensorDeviceClass.TIMESTAMP),
]


async def async_setup_entry(hass, entry: PilotEntry, add) -> None:
    pilot = entry.runtime_data
    add([SystemSensor(pilot, spec) for spec in SYSTEM])
    entry.async_on_unload(add_packs(pilot, add, lambda pl, pack: [PackSensor(pl, spec, pack) for spec in PACK]))


class _Base(SensorEntity):
    spec: Spec

    def _setup(self, spec: Spec) -> None:
        self.spec = spec
        self._attr_native_unit_of_measurement = spec.unit
        self._attr_device_class = spec.device_class
        self._attr_state_class = spec.state_class
        if spec.precision is not None:
            self._attr_suggested_display_precision = spec.precision
        if spec.options:
            self._attr_options = spec.options


class SystemSensor(PilotEntity, _Base):
    def __init__(self, pilot, spec: Spec) -> None:
        super().__init__(pilot, spec.key)
        self._setup(spec)

    @property
    def native_value(self):
        return self.spec.value(self.d)

    @property
    def extra_state_attributes(self):
        return self.spec.attrs(self.d) if self.spec.attrs else None


class PackSensor(PackEntity, _Base):
    def __init__(self, pilot, spec: Spec, pack: dict) -> None:
        super().__init__(pilot, spec.key, pack)
        self._setup(spec)

    @property
    def native_value(self):
        return self.spec.value(self.pack)

    @property
    def extra_state_attributes(self):
        return self.spec.attrs(self.pack) if self.spec.attrs else None
