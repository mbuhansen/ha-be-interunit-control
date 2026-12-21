"""One Battery-Emulator as seen over MQTT: its last /info payload and its online state (LWT)."""

from __future__ import annotations

from typing import Any

from . import profiles
from .profiles import Profile

STALE_S = 90.0  # no /info for this long: the data is too old to act on
ROLES = ("pack", "controller", "ignore")


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class Pack:
    """Live data of one emulator. role 'pack' is one BMW i3 pack, 'controller' the emulator that joins them."""

    def __init__(
        self, topic: str, name: str | None = None, role: str = "pack", controller: str | None = None, profile: str | None = None
    ) -> None:
        self.topic = topic
        self.name = name or topic
        self.role = role
        self.controller = controller
        self.lwt: str | None = None  # "online" / "offline" from <topic>/status
        self.last_seen: float = 0.0  # time of the last /info
        self.raw: dict[str, Any] = {}
        self.has_multi = False  # it publishes /info_multi: an installation of several packs
        self.role_manual = False  # the role was set in the web UI: discovery leaves it alone
        self.profile_key = profiles.get(profile).key  # the battery type
        self.auto_allowed = True  # auto balancing may pick it
        self.balance_next = False  # balance it once the next charge stops, auto or not
        # Every cell, from <topic>/spec_data (Battery-Emulator's "send all cell voltages", once a minute)
        self.cells: list[float | None] = []
        self.cells_balancing: list[bool] = []
        self.cells_at: float | None = None
        self.cells_soc: float | None = None

    @property
    def profile(self) -> Profile:
        return profiles.get(self.profile_key)

    # --- input -------------------------------------------------------------------------------------------------

    def update_info(self, payload: dict[str, Any], now: float) -> None:
        self.raw = payload
        self.last_seen = now

    def update_cells(self, payload: dict[str, Any], now: float) -> bool:
        """Every cell voltage. Kept from before while the pack sleeps (its values are frozen then). A reading outside
        the battery type's range, or one the BMS did not give, is None."""
        volts = payload.get("cell_voltages")
        if not isinstance(volts, list) or not volts or self.sleeping:
            return False
        prof = self.profile
        cells: list[float | None] = []
        for v in volts:
            x = _num(v)
            cells.append(x if x is not None and prof.cell_min_v <= x <= prof.cell_max_v else None)
        if not any(c is not None for c in cells):
            return False
        flags = payload.get("cell_balancing")
        self.cells = cells
        self.cells_balancing = [bool(f) for f in flags][: len(cells)] if isinstance(flags, list) else []
        self.cells_at = now
        self.cells_soc = self.soc
        return True

    def cells_dict(self) -> dict[str, Any] | None:
        if not self.cells:
            return None
        return {
            "v": self.cells,
            "balancing": self.cells_balancing,
            "at": self.cells_at,
            "soc": self.cells_soc,
            "per_module": self.profile.cells_per_module,
        }

    def update_status(self, text: str) -> None:
        self.lwt = text.strip().lower() or None

    # --- values ------------------------------------------------------------------------------------------------

    def get(self, key: str) -> float | None:
        return _num(self.raw.get(key))

    @property
    def soc(self) -> float | None:
        return self.get("SOC_real") if "SOC_real" in self.raw else self.get("SOC")

    @property
    def soc_havrla(self) -> float | None:
        key = self.profile.rest_soc_key
        return self.get(key) if key else None

    @property
    def voltage(self) -> float | None:
        return self.get("battery_voltage")

    @property
    def current(self) -> float | None:
        return self.get("battery_current")

    @property
    def power(self) -> float | None:
        """W, positive while charging (Battery-Emulator's sign)."""
        return self.get("stat_batt_power")

    @property
    def cell_min_v(self) -> float | None:
        return self.get("cell_min_voltage")

    @property
    def cell_max_v(self) -> float | None:
        return self.get("cell_max_voltage")

    @property
    def delta_mv(self) -> float | None:
        if self.cell_min_v is None or self.cell_max_v is None:
            return None
        return round((self.cell_max_v - self.cell_min_v) * 1000.0, 1)

    @property
    def remaining_wh(self) -> float | None:
        return self.get("remaining_capacity_real")

    @property
    def total_wh(self) -> float | None:
        return self.get("total_capacity")

    @property
    def soh(self) -> float | None:
        return self.get("state_of_health")

    @property
    def bms_status(self) -> str | None:
        value = self.raw.get("bms_status")
        return str(value) if value is not None else None

    @property
    def balancing_status(self) -> str | None:
        value = self.raw.get("balancing_status")
        return str(value) if value is not None else None

    @property
    def pause_status(self) -> str | None:
        value = self.raw.get("pause_status")
        return str(value) if value is not None else None

    # --- derived state -----------------------------------------------------------------------------------------

    def online(self, now: float) -> bool:
        """Connected (LWT not offline) and /info heard recently."""
        return self.lwt != "offline" and self.last_seen > 0 and now - self.last_seen < STALE_S

    @property
    def sleeping(self) -> bool:
        """Balancing: the pack sleeps and the emulator keeps sending frozen values, which must not be used."""
        if not self.profile.sleeps_when_balancing:
            return False
        return self.balancing_status == "Active" or self.bms_status == "STANDBY"

    @property
    def paused(self) -> bool:
        return self.pause_status in ("PAUSED", "PAUSING")

    @property
    def faulted(self) -> bool:
        """An error on the emulator: opened by hand (equipment stop) or something serious from the battery."""
        return self.bms_status == "FAULT" or self.raw.get("emulator_status") == "ERROR"

    @property
    def cells_valid(self) -> bool:
        """The cell values are a real reading, not a boot default or a glitch (Battery 1 once showed 1867 mV)."""
        lo, hi, volt = self.cell_min_v, self.cell_max_v, self.voltage
        if lo is None or hi is None:
            return False
        prof = self.profile
        if not (prof.cell_min_v <= lo <= prof.cell_max_v and prof.cell_min_v <= hi <= prof.cell_max_v and hi >= lo):
            return False
        if hi - lo > 0.300:
            return False
        if lo == hi == 3.7:  # Battery-Emulator's default before the first reading
            return False
        return volt is None or volt > prof.min_pack_v

    def usable(self, now: float) -> bool:
        """The live values may be used for counting and measuring."""
        return self.online(now) and not self.sleeping and self.cells_valid and self.soc is not None

    def to_dict(self, now: float) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "name": self.name,
            "role": self.role,
            "controller": self.controller,
            "profile": self.profile_key,
            "profile_name": self.profile.name,
            "can_balance": self.profile.balancing_command,
            "auto_allowed": self.auto_allowed,
            "balance_next": self.balance_next,
            "online": self.online(now),
            "lwt": self.lwt,
            "age_s": round(now - self.last_seen, 1) if self.last_seen else None,
            "soc": self.soc,
            "soc_havrla": self.soc_havrla,
            "voltage": self.voltage,
            "current": self.current,
            "power": self.power,
            "cell_min_v": self.cell_min_v,
            "cell_max_v": self.cell_max_v,
            "delta_mv": self.delta_mv if self.cells_valid and not self.sleeping else None,
            "remaining_wh": self.remaining_wh,
            "total_wh": self.total_wh,
            "soh": self.soh,
            "bms_status": self.bms_status,
            "balancing_status": self.balancing_status,
            "pause_status": self.pause_status,
            "sleeping": self.sleeping,
            "software_version": self.raw.get("software_version"),
            "hardware": self.raw.get("hardware"),
        }
