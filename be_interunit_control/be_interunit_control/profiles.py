"""Battery types. Everything that differs between packs lives here; the rest (MQTT, status, rejoin, energy counting,
the Predbat window) is the same for every pack Battery-Emulator runs. A new type is one more entry in PROFILES."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    key: str
    name: str
    nominal_wh: float | None  # None: the emulator's own total_capacity
    full_cell_v: float  # full: the highest cell at or above this, at low current
    empty_cell_v: float  # empty: the lowest cell at or below this
    cell_min_v: float  # cell readings outside this range are glitches
    cell_max_v: float
    min_pack_v: float  # a pack voltage at or below this is not a real reading (0: no check)
    rest_soc_key: str | None  # a voltage-based SoC the emulator publishes, trustworthy at rest
    balancing_command: bool  # it can be told to balance (STARTBALANCING / STOPBALANCING)
    sleeps_when_balancing: bool  # it sleeps while it balances and its values are frozen
    cells_per_module: int = 0  # the cell monitor draws a line between modules (0: none)

    def to_dict(self) -> dict[str, object]:
        return {"key": self.key, "name": self.name, "balancing_command": self.balancing_command, "cells_per_module": self.cells_per_module}


PROFILES: dict[str, Profile] = {
    p.key: p
    for p in (
        Profile(
            key="bmw_i3",
            name="BMW i3",
            nominal_wh=22040.0,  # what a BMW i3 94Ah BMS reports, the same on every pack
            full_cell_v=4.10,
            empty_cell_v=3.40,
            cell_min_v=2.5,
            cell_max_v=4.3,
            min_pack_v=200.0,
            rest_soc_key="bmwi3_soc_havrla",
            balancing_command=True,
            sleeps_when_balancing=True,
            cells_per_module=12,  # 94Ah: 8 modules of 12 cells
        ),
        Profile(
            key="nmc",
            name="Generic NMC",
            nominal_wh=None,
            full_cell_v=4.10,
            empty_cell_v=3.40,
            cell_min_v=2.5,
            cell_max_v=4.3,
            min_pack_v=0.0,
            rest_soc_key=None,
            balancing_command=False,
            sleeps_when_balancing=False,
        ),
        Profile(
            key="lfp",
            name="Generic LFP",
            nominal_wh=None,
            full_cell_v=3.45,
            empty_cell_v=2.95,
            cell_min_v=2.0,
            cell_max_v=3.7,
            min_pack_v=0.0,
            rest_soc_key=None,
            balancing_command=False,
            sleeps_when_balancing=False,
        ),
    )
}
DEFAULT = "bmw_i3"


def get(key: str | None) -> Profile:
    return PROFILES.get(key or DEFAULT, PROFILES[DEFAULT])
