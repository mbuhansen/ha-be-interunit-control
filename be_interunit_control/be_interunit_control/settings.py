"""The user's settings: thresholds and sources, with defaults and limits."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any


@dataclass
class Settings:
    # Balancing need, from the cell delta measured near full
    watch_mv: float = 10.0
    needed_mv: float = 15.0
    measure_soc: float = 90.0  # delta only counts above this SoC
    measure_current_a: float = 5.0  # and below this current (near rest)
    measure_minutes: float = 10.0  # median over this long
    max_days_between: int = 90  # needed anyway after this many days
    # Balancing window
    start_soc: float = 95.0  # the pack must be this full when it goes out
    balancing_hours: float = 12.0
    price_margin: float = 0.10  # an hour is expensive above median * (1 + margin)
    energy_margin: float = 0.20  # the other packs must cover the expected discharge + this
    plan_days: int = 7  # look this far ahead for the cheapest window (weekends are often cheapest)
    defer_margin: float = 30.0  # øre/kWh: a later window must be this much cheaper on average to be waited for
    needed_within_days: int = 7  # a pack that needs it is balanced within this many days of first needing it
    watch_within_days: int = 14  # and one on watch within this many days of first watch
    # Energy counting
    inverter_max_soc: float = 100.0  # the inverter's maximum SoC: stopped there, the packs are full
    inverter_min_soc: float = 5.0  # the inverter's usual minimum SoC: stopped there, the stored energy is 0
    controller_min_soc: float = 0.0  # the controller's SoC scaling: the real SoC it reports as 0 % (negative: more is used)
    # Charge taper: near full, a pack that is ahead of the others gets the inverter's charge rate lowered (off by default)
    taper_enabled: bool = False
    taper_cell_v: float = 4.095  # the leading pack's highest cell at or above this
    taper_lead_pct: float = 3.0  # and its SoC this many points above the lowest pack's
    taper_step_w: float = 100.0  # each minute the leading pack is still at the limit: this much lower
    taper_min_w_pack: float = 400.0  # never below this per pack that is in
    charge_rate_entity: str = "number.plenticore_l_g3_set_charge_rate"
    # Automation (off: recommends and logs what it would do)
    auto_balancing: bool = False
    # Home Assistant sources
    price_service: str = "open_spot_forecast.get_forecast"  # 7-day prices; empty: Predbat's rates only
    price_entry_id: str = ""  # the Open Spot Forecast entry, only needed with more than one region
    predbat_rates_entity: str = "predbat.rates"  # the fallback when the price service gives nothing
    predbat_soc_entity: str = "predbat.soc_kw_best"
    compare_entity: str = ""  # optional, shown next to the stored energy (e.g. the inverter's SoC)
    inverter_power_entity: str = ""  # optional: the battery power the inverter measures, shown next to the packs' sum
    inverter_power_factor: float = -1.0  # times this gives Battery-Emulator's sign (charging positive); -1 for Kostal

    @property
    def scale_factor(self) -> float:
        """A pack's real capacity times this is its capacity on the controller's scale (the one the inverter sees)."""
        return 1.0 - self.controller_min_soc / 100.0

    def scaled_soc(self, soc: float) -> float:
        """A pack's real SoC on the controller's scale, 0 to 100 %."""
        low = self.controller_min_soc
        return max(0.0, min(100.0, (soc - low) / (100.0 - low) * 100.0))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def update(self, data: dict[str, Any]) -> list[str]:
        """Apply the known keys that pass their limits. Returns the problems found (nothing is applied then)."""
        errors: list[str] = []
        new: dict[str, Any] = {}
        types = {f.name: f.type for f in fields(self)}
        for key, value in data.items():
            if key not in types:
                errors.append(f"unknown setting {key}")
                continue
            current = getattr(self, key)
            try:
                if isinstance(current, bool):
                    if not isinstance(value, bool):
                        raise ValueError
                    parsed: Any = value
                elif isinstance(current, int):
                    parsed = int(value)
                elif isinstance(current, float):
                    parsed = float(value)
                else:
                    parsed = str(value).strip()
            except (TypeError, ValueError):
                errors.append(f"{key}: wrong type")
                continue
            low_high = LIMITS.get(key)
            if low_high and not (low_high[0] <= parsed <= low_high[1]):
                errors.append(f"{key}: must be between {low_high[0]} and {low_high[1]}")
                continue
            new[key] = parsed
        merged = {**self.to_dict(), **new}
        if merged["watch_mv"] > merged["needed_mv"]:
            errors.append("watch_mv must not be above needed_mv")
        if errors:
            return errors
        for key, value in new.items():
            setattr(self, key, value)
        return []

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Settings":
        settings = cls()
        if data:
            known = {f.name for f in fields(cls)}
            # needed_mv first: watch_mv is checked against it
            for key, value in sorted(data.items(), key=lambda kv: kv[0] != "needed_mv"):
                if key in known:
                    settings.update({key: value})  # one by one: a value outside today's limits keeps its default
            if settings.watch_mv > settings.needed_mv:
                settings.watch_mv = settings.needed_mv
        return settings


LIMITS: dict[str, tuple[float, float]] = {
    "watch_mv": (3, 200),
    "needed_mv": (5, 300),
    "measure_soc": (70, 100),
    "measure_current_a": (0.5, 30),
    "measure_minutes": (2, 120),
    "max_days_between": (7, 365),
    "start_soc": (80, 100),
    "balancing_hours": (12, 24),
    "price_margin": (0, 1),
    "energy_margin": (0, 2),
    "plan_days": (1, 9),
    "defer_margin": (0, 500),
    "needed_within_days": (1, 30),
    "watch_within_days": (1, 60),
    "inverter_min_soc": (0, 50),
    "controller_min_soc": (-10, 50),  # Battery-Emulator's own limits
    "taper_cell_v": (3.3, 4.25),
    "taper_lead_pct": (0.5, 20),
    "taper_step_w": (50, 1000),
    "taper_min_w_pack": (100, 3000),
    "inverter_power_factor": (-1000, 1000),
    "inverter_max_soc": (50, 100),
}
