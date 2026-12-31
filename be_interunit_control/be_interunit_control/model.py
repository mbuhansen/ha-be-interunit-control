"""What is learned about one pack over time: its usable capacity, the energy in it, the cell delta near full and its
balancings. Pure logic: time comes in as an argument, so it can be tested without waiting."""

from __future__ import annotations

import time
from datetime import datetime
from statistics import median, median_low
from typing import Any

from .pack import Pack
from .settings import Settings

CAP_WINDOW_S = 180 * 86400.0  # measurements older than this are not used
CAP_AGREE = 0.03  # a counted measurement counts once another one lies within 3 % of it
CAP_SAME_FULL_S = 6 * 3600.0  # full readings closer than this are one and the same full charge
CAP_READINGS_KEPT = 400
CAP_FULL_SOC = 98.0  # the BMS at full is only measured at this SoC or more: below it the SoC may lag behind the energy
CAP_FULL_MEDIAN = 5  # the capacity from the BMS at full: the median of this many of the latest measurements
CAP_LAG_WINDOW_S = 3600.0  # at full the BMS's SoC and remaining energy are compared over this long
CAP_LAG_POINTS = 2.0  # the SoC rose this many points more than the remaining energy: that one has not followed yet
CAP_STEADY_S, CAP_STEADY_POINTS = 300.0, 1.0  # and over the last 5 minutes they may not move apart more than this
CAP_WAIT_S = 2 * 3600.0  # the measurement at full waits at most this long for the BMS
CAP_WAIT_OUT_WH = 100.0  # and only until the pack has given this much
CAP_UNCHECKED_LOW = 0.95  # up to 0.12.15 nothing was compared: a measurement below this share of the highest is dropped
SOC_LOG_EVERY_S = 60.0
DELTA_GAP_S = 120.0  # samples further apart than this do not belong to one measurement
NOMINAL_WH = 22040.0  # without a pack to ask: a BMW i3 94Ah
CAP_MIN_SHARE, CAP_MAX_SHARE = 0.35, 1.1  # a learned capacity outside this share of nominal is a measuring error
MAX_GAP_S = 600.0  # longer without data: do not integrate across the gap (and a capacity measurement is broken)
BMS_SAMPLE_EVERY_S = 300.0
BMS_SAMPLES_KEPT = 288  # one day of 5-minute samples
LEARN_WEIGHT = 0.2
DAILY_KEPT = 60
LOG_KEPT = 30
MIN_BALANCING_S = 4 * 3600  # a sleep this long counts as a balancing
EDGE_S = 600.0  # the delta at the start and the end of a balancing: median over these 10 minutes
EDGE_MIN_SAMPLES = 3
WAKE_WINDOW_S = 1200.0  # the end value must be measured within this after waking up
BALANCED_MV = 5.0  # a delta at or below this: balanced (the pack was likely done before the time ran out)
BMS_PULL_WH_H = 500.0  # the BMS-based energy is pulled toward the BMS's figure by at most this per hour
BMS_WAKE_HOLD_S = 600.0  # and not at all this long after waking: the SoC often jumps then
RATE_SESSIONS = 3  # recommended hours from the median rate of this many sessions
REC_MIN_H, REC_MAX_H = 4.0, 24.0


def _today(now: float) -> str:
    return datetime.fromtimestamp(now).strftime("%Y-%m-%d")


def _is_balancing(entry: dict[str, Any]) -> bool:
    return (entry.get("hours") or 0.0) * 3600 >= MIN_BALANCING_S


class PackModel:
    def __init__(self, state: dict[str, Any] | None = None) -> None:
        s = state or {}
        self.bms_ratio: list[float] = list(s.get("bms_ratio", []))
        self.bms_sample_at: float = s.get("bms_sample_at", 0.0)
        self.learned_wh: float | None = s.get("learned_wh")
        self.learned_n: int = s.get("learned_n", 0)
        self.learned_at: float | None = s.get("learned_at")
        # Capacity measurements: {"t", "wh", "src": "full" (the BMS at full) or "counted" (Wh counted over a swing)}
        self.cap_readings: list[dict[str, Any]] = list(s.get("cap_readings", []))
        # Up to 0.12.12 the BMS was measured at full at any SoC and the highest one held, which came out too high. Those
        # (without a SoC) are dropped, and the energy counted down from that capacity is moved with it once, see step
        self.cap_before: float | None = s.get("cap_before")
        old = [r for r in self.cap_readings if r["src"] == "full" and "soc" not in r]
        if old:
            if not any(r["src"] == "counted" for r in self.cap_readings):
                agree = [r["wh"] for r in old if any(o is not r and abs(o["wh"] - r["wh"]) <= CAP_AGREE * r["wh"] for o in old)]
                self.cap_before = max(agree) if agree else None
            self.cap_readings = [r for r in self.cap_readings if r not in old]
        # Up to 0.12.15 the BMS was measured at full also when its SoC had just jumped and its remaining energy had not
        # followed, which came out too low. Those are dropped the same way
        unchecked = [r for r in self.cap_readings if r["src"] == "full" and not r.get("settled")]
        low = [r for r in unchecked if r["wh"] < CAP_UNCHECKED_LOW * max(u["wh"] for u in unchecked)]
        if low:
            if self.cap_before is None and not any(r["src"] == "counted" for r in self.cap_readings):
                self.cap_before = median_low(r["wh"] for r in [r for r in self.cap_readings if r["src"] == "full"][-CAP_FULL_MEDIAN:])
            self.cap_readings = [r for r in self.cap_readings if r not in low]
        self.soc_log: list[list[float]] = list(s.get("soc_log", []))  # [time, SoC, remaining Wh], one a minute
        # The inverter stopped at full but the BMS had not settled: {"t", "out": discharged_wh then}
        self.full_wait: dict[str, float] | None = s.get("full_wait")
        self.energy_wh: float | None = s.get("energy_wh")
        # The same frame from the BMS: moves with the counted DC energy and is pulled toward the BMS's own figure by
        # at most BMS_PULL_WH_H, so a jump in its SoC is spread out. Held while asleep and just after waking
        self.bms_wh: float | None = s.get("bms_wh")
        self.bms_held = False  # held at full by the engine while the inverter is at its maximum: not kept over a restart
        self.awake_since: float | None = s.get("awake_since")
        self.anchor: str | None = s.get("anchor")  # "soc" (first guess), "bms" (calibrated by hand), "full", "empty" (the inverter's minimum)
        self.anchor_at: float | None = s.get("anchor_at")
        # Energy counted since the last anchor: {"from": "full"/"empty", "net_wh", "t", "broken", "learned"}
        self.swing: dict[str, Any] | None = s.get("swing")
        self.delta_run: list[list[float]] = []  # [time, mV, SoC]; not kept over a restart: old samples must not mix with new
        self.delta_daily: list[dict[str, Any]] = list(s.get("delta_daily", []))
        self.last_balanced: float | None = s.get("last_balanced")
        self.balancing_log: list[dict[str, Any]] = list(s.get("balancing_log", []))
        for entry in self.balancing_log:
            if not _is_balancing(entry):  # up to 0.12.3 a short sleep got a rate too
                entry["rate_mv_h"] = entry["done_early"] = None
            elif entry.get("rate_mv_h") is None:  # up to 0.12.6 a balancing needed 6 hours: count the ones from 4
                self._rate(entry)
                if self.last_balanced is None or entry.get("end", 0.0) > self.last_balanced:
                    self.last_balanced = entry.get("end")
        self.sleep_since: float | None = s.get("sleep_since")
        self.sleep_delta_start: float | None = s.get("sleep_delta_start")  # live delta just before it fell asleep
        if self.sleep_since is not None:  # up to 0.12.7 the start of a new sleep was not used as the end of the last
            self._end_from_next_start(self.sleep_since, self.sleep_delta_start)
        self.recent_delta: list[list[float]] = []  # the last 10 minutes near full and at rest
        self.wake_at: float | None = None
        self.wake_run: list[float] = []
        # Kept over a restart: a short one (an update) is counted across, so a capacity measurement goes on
        self.last_t: float | None = s.get("last_t")
        self.last_p: float | None = s.get("last_p")
        self.charged_wh: float = s.get("charged_wh", 0.0)  # raw DC totals, for display
        self.discharged_wh: float = s.get("discharged_wh", 0.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bms_ratio": self.bms_ratio,
            "bms_sample_at": self.bms_sample_at,
            "learned_wh": self.learned_wh,
            "learned_n": self.learned_n,
            "learned_at": self.learned_at,
            "cap_readings": self.cap_readings,
            "cap_before": self.cap_before,
            "soc_log": self.soc_log,
            "full_wait": self.full_wait,
            "energy_wh": self.energy_wh,
            "bms_wh": self.bms_wh,
            "awake_since": self.awake_since,
            "anchor": self.anchor,
            "anchor_at": self.anchor_at,
            "swing": self.swing,
            "delta_daily": self.delta_daily,
            "last_balanced": self.last_balanced,
            "balancing_log": self.balancing_log,
            "sleep_since": self.sleep_since,
            "sleep_delta_start": self.sleep_delta_start,
            "charged_wh": self.charged_wh,
            "discharged_wh": self.discharged_wh,
            "last_t": self.last_t,
            "last_p": self.last_p,
        }

    # --- capacity ----------------------------------------------------------------------------------------------

    @property
    def bms_estimate_wh(self) -> float | None:
        return median(self.bms_ratio) if len(self.bms_ratio) >= 3 else None

    def full_capacity(self, now: float | None = None) -> dict[str, Any] | None:
        """The BMS at full: the median of the latest measurements, so one jump in the BMS does not come through
        (of two the lowest: a measurement is rather too high than too low)."""
        now = now if now is not None else time.time()
        latest = [r for r in self.cap_readings if r["src"] == "full" and now - r["t"] <= CAP_WINDOW_S][-CAP_FULL_MEDIAN:]
        return {"t": latest[-1]["t"], "wh": median_low(r["wh"] for r in latest), "src": "full"} if latest else None

    def counted_capacity(self, now: float | None = None) -> dict[str, Any] | None:
        """Counted between full and the inverter's minimum: the highest confirmed of the last 180 days, else the
        latest one. It comes before anything the BMS says."""
        now = now if now is not None else time.time()
        recent = [r for r in self.cap_readings if r["src"] == "counted" and now - r["t"] <= CAP_WINDOW_S]
        confirmed = [
            r for r in recent if any(o is not r and abs(o["wh"] - r["wh"]) <= CAP_AGREE * r["wh"] for o in recent)
        ]
        if confirmed:
            return max(confirmed, key=lambda r: r["wh"])
        return recent[-1] if recent else None

    def _add_reading(self, wh: float, now: float, src: str, nominal_wh: float, soc: float | None = None) -> bool:
        if not (CAP_MIN_SHARE * nominal_wh <= wh <= CAP_MAX_SHARE * nominal_wh):
            return False
        last_full = next((r for r in reversed(self.cap_readings) if r["src"] == "full"), None)
        if src == "full" and last_full is not None and 0 <= now - last_full["t"] < CAP_SAME_FULL_S:
            last_full["wh"], last_full["soc"], last_full["settled"] = round(wh, 1), soc, True  # still the same full charge: its latest (settled) value
        else:
            self.cap_readings.append({"t": now, "wh": round(wh, 1), "src": src} | ({"soc": soc, "settled": True} if src == "full" else {}))
        self.cap_readings = [r for r in self.cap_readings if now - r["t"] <= CAP_WINDOW_S][-CAP_READINGS_KEPT:]
        return True

    def capacity(
        self, pack: Pack | None = None, now: float | None = None, base: float = 5.0, factor: float = 1.0
    ) -> tuple[float, str]:
        """Capacity in Wh on Predbat's scale (0 to 100 %, the inverter's minimum at base %) and where it comes from:
        counted (between full and the minimum, scaled up), full (the BMS at full), bms (preliminary), soh or nominal.
        factor (Settings.scale_factor) brings the BMS's and the nominal capacity, which are for the real 0 to 100 %, to
        the controller's scale. A counted one was measured between the inverter's own limits and is on it already."""
        counted = self.counted_capacity(now)
        if counted:
            return counted["wh"] / (1.0 - base / 100.0), "counted"
        if self.cap_before is not None:  # until the energy is moved too, see _move_to_new_capacity
            return self.cap_before * factor, "full"
        held = self.full_capacity(now)
        if held:
            return held["wh"] * factor, held["src"]
        if self.bms_estimate_wh:
            return self.bms_estimate_wh * factor, "bms"
        nominal = self.nominal_wh(pack) * factor
        if pack is not None and pack.soh:
            return nominal * pack.soh / 100.0, "soh"
        return nominal, "nominal"

    def usable_wh(
        self, pack: Pack | None = None, now: float | None = None, base: float = 5.0, factor: float = 1.0
    ) -> float:
        """What can be taken out between full and the inverter's minimum: the frame the energy is counted in."""
        return self.capacity(pack, now, base, factor)[0] * (1.0 - base / 100.0)

    @staticmethod
    def nominal_wh(pack: Pack | None) -> float:
        """The battery type's nominal capacity, or what the emulator reports as its total."""
        if pack is None:
            return NOMINAL_WH
        if pack.profile.nominal_wh:
            return pack.profile.nominal_wh
        total = pack.total_wh
        return total if total and total > 0 else NOMINAL_WH

    def _learn(self, cap_wh: float, now: float, nominal_wh: float = NOMINAL_WH) -> bool:
        if not (CAP_MIN_SHARE * nominal_wh <= cap_wh <= CAP_MAX_SHARE * nominal_wh):
            return False
        self.learned_wh = cap_wh if self.learned_wh is None else (1 - LEARN_WEIGHT) * self.learned_wh + LEARN_WEIGHT * cap_wh
        self.learned_n += 1
        self.learned_at = now
        self._add_reading(cap_wh, now, "counted", nominal_wh)
        return True

    # --- the step on every /info -------------------------------------------------------------------------------

    def step(self, pack: Pack, now: float, settings: Settings) -> list[str]:
        """Take one /info into account. Returns messages for the event log."""
        events: list[str] = []
        events += self._track_sleep(pack, now)
        events += self._move_to_new_capacity(pack, now, settings)
        if not pack.usable(now):
            # No counting across a gap or over frozen values; a measuring run is broken off.
            self.last_t = self.last_p = None
            self.delta_run = []
            self.recent_delta = []
            if pack.online(now) and pack.sleeping:
                self.full_wait = None  # it went to balance: its values are frozen
            return events

        self._log_soc(pack, now)
        events += self._measure_full_late(pack, now, settings)
        cap = self.usable_wh(pack, now, settings.inverter_min_soc, settings.scale_factor)
        soc = pack.soc or 0.0
        current = pack.current or 0.0
        power = pack.power or 0.0

        if self.energy_wh is None:
            # The only use of the SoC as a value: a first guess until the first anchor (full or the inverter's minimum)
            base = settings.inverter_min_soc
            self.energy_wh = cap * max(0.0, settings.scaled_soc(soc) - base) / (100.0 - base)
            self.anchor, self.anchor_at = "soc", now

        base = settings.inverter_min_soc
        bms_target = self._bms_target(pack, cap, settings)
        if self.bms_wh is None:
            self.bms_wh = bms_target

        if self.swing is not None and (self.last_t is None or now - self.last_t > MAX_GAP_S):
            self.swing["broken"] = True  # energy went uncounted: no capacity from this swing
        # Integrate the pack's own DC power (trapezoid), 1:1: the charge and discharge losses are Predbat's
        if self.last_t is not None and self.last_p is not None and 0 < now - self.last_t <= MAX_GAP_S:
            dt = now - self.last_t
            dwh = (self.last_p + power) / 2.0 * dt / 3600.0
            if dwh > 0:
                self.charged_wh += dwh
            else:
                self.discharged_wh += -dwh
            self.energy_wh += dwh
            if self.swing is not None:
                self.swing["net_wh"] += dwh
            if self.bms_wh is not None and not self.bms_held:
                self.bms_wh += dwh
                if bms_target is not None and (self.awake_since is None or now - self.awake_since >= BMS_WAKE_HOLD_S):
                    step = BMS_PULL_WH_H * dt / 3600.0
                    self.bms_wh += max(-step, min(step, bms_target - self.bms_wh))
        self.last_t, self.last_p = now, power
        self.energy_wh = max(0.0, min(self.energy_wh, cap))  # never above 100 %
        if self.bms_wh is not None:
            self.bms_wh = max(0.0, min(self.bms_wh, cap))

        # A BMS-based capacity sample now and then
        remaining = pack.remaining_wh
        if remaining and 30.0 <= soc <= 95.0 and now - self.bms_sample_at >= BMS_SAMPLE_EVERY_S:
            self.bms_ratio.append(remaining / (soc / 100.0))
            self.bms_ratio = self.bms_ratio[-BMS_SAMPLES_KEPT:]
            self.bms_sample_at = now

        events += self._anchors(pack, now, settings, cap, soc, current)
        events += self._measure_delta(pack, now, settings, soc, current)
        events += self._measure_edges(pack, now, settings, soc, current)
        return events

    @staticmethod
    def _bms_target(pack: Pack, cap: float, settings: Settings) -> float | None:
        """The energy above the inverter's minimum by the BMS's own SoC."""
        base = settings.inverter_min_soc
        soc = pack.get("SOC") if pack.get("SOC") is not None else pack.soc
        return cap * max(0.0, settings.scaled_soc(soc) - base) / (100.0 - base) if soc is not None else None

    def _move_to_new_capacity(self, pack: Pack, now: float, settings: Settings) -> list[str]:
        """Once, after the old measurements at full were dropped: the capacity and the energy change together. Energy
        counted down from full started too high by the same as the capacity; a share of the capacity (calibrated or a
        first guess) and the BMS-based energy start anew from the BMS. Counted up from the minimum it is right as it is.
        It waits for a SoC to trust: the frozen one of a pack asleep, or awake with valid cells and settled."""
        if self.cap_before is None or not pack.online(now):
            return []
        settled = pack.usable(now) and (self.awake_since is None or now - self.awake_since >= BMS_WAKE_HOLD_S)
        if not (pack.soc and (settled or pack.sleeping)):
            return []
        before = self.usable_wh(pack, now, settings.inverter_min_soc, settings.scale_factor)
        self.cap_before = None
        cap = self.usable_wh(pack, now, settings.inverter_min_soc, settings.scale_factor)
        self.bms_wh = self._bms_target(pack, cap, settings)
        if self.energy_wh is not None and self.anchor == "full":
            self.energy_wh = max(0.0, min(cap, self.energy_wh + cap - before))
        elif self.energy_wh is not None and self.anchor in ("bms", "soc"):
            self.energy_wh = self.bms_wh
        return [f"usable capacity measured anew: {before / 1000:.2f} kWh above the minimum before, now {cap / 1000:.2f} kWh"]

    def _log_soc(self, pack: Pack, now: float) -> None:
        """The BMS's SoC and remaining energy of the last hour (before the stop at full, while that waits). What was
        logged before a sleep is kept for an hour after it, as the SoC often jumps at waking."""
        if pack.soc is None or pack.remaining_wh is None or (self.soc_log and now - self.soc_log[-1][0] < SOC_LOG_EVERY_S):
            return
        self.soc_log.append([now, pack.soc, pack.remaining_wh])
        if self.awake_since is None or now - self.awake_since >= CAP_LAG_WINDOW_S:
            first = (self.full_wait["t"] if self.full_wait else now) - CAP_LAG_WINDOW_S
            self.soc_log = [r for r in self.soc_log if r[0] >= first]

    def _bms_settled(self, soc: float, remaining: float, now: float) -> bool:
        """The BMS's remaining energy has followed its SoC. When the SoC jumps up near full, the remaining energy can
        stay behind for most of an hour (28 Dec 2026: 44 minutes) and the capacity from the two comes out too low."""
        per_point = remaining / soc  # Wh for one point of SoC
        for t, was_soc, was_remaining in self.soc_log:
            ahead = (soc - was_soc) - (remaining - was_remaining) / per_point
            if ahead > CAP_LAG_POINTS or (now - t <= CAP_STEADY_S and abs(ahead) > CAP_STEADY_POINTS):
                return False
        return True

    def _measure_full_late(self, pack: Pack, now: float, settings: Settings) -> list[str]:
        """The measurement at full that waited for the BMS. The energy counted from full moves with the capacity."""
        wait = self.full_wait
        if wait is None:
            return []
        soc, remaining = pack.soc, pack.remaining_wh
        if (
            not soc or not remaining or soc < CAP_FULL_SOC or now - wait["t"] > CAP_WAIT_S
            or self.discharged_wh - wait["out"] > CAP_WAIT_OUT_WH
        ):
            self.full_wait = None
            return ["capacity at full not measured: the BMS's remaining energy did not follow its SoC in time"]
        if not self._bms_settled(soc, remaining, now):
            return []
        self.full_wait = None
        base, factor = settings.inverter_min_soc, settings.scale_factor
        before = self.usable_wh(pack, now, base, factor)
        if not self._add_reading(remaining / (soc / 100.0), now, "full", self.nominal_wh(pack), soc):
            return []
        cap = self.usable_wh(pack, now, base, factor)
        if self.anchor == "full":
            if self.energy_wh is not None:
                self.energy_wh = max(0.0, min(cap, self.energy_wh + cap - before))
            if self.bms_wh is not None:
                self.bms_wh = max(0.0, min(cap, self.bms_wh + cap - before))
        return [f"capacity measured at full, {(now - wait['t']) / 60:.0f} min after the stop: the BMS had to settle first"]

    def _anchors(self, pack: Pack, now: float, settings: Settings, cap: float, soc: float, current: float) -> list[str]:
        # Full and the minimum are set by the engine when the inverter stops there. The cells only as a safety net:
        # below what the inverter should ever take, the pack is at its minimum whatever is counted.
        if (pack.cell_min_v or 9.0) <= pack.profile.empty_cell_v and self.anchor != "empty":
            return self.set_empty(pack, now, settings)
        return []

    def set_full(self, pack: Pack, now: float, settings: Settings) -> list[str]:
        """The inverter stopped at its maximum SoC: the usable capacity. All packs follow the same voltage, so every
        pack that is in counts as full."""
        events: list[str] = []
        remaining, soc = pack.remaining_wh, pack.soc
        self.full_wait = None
        if remaining and soc and soc >= CAP_FULL_SOC:
            if self._bms_settled(soc, remaining, now):
                self._add_reading(remaining / (soc / 100.0), now, "full", self.nominal_wh(pack), soc)
            else:
                self.full_wait = {"t": now, "out": self.discharged_wh}
                events.append("capacity at full not measured yet: the BMS's remaining energy has not followed its SoC")
        sw = self.swing
        if sw and sw.get("from") == "empty" and not sw.get("learned", sw.get("ok") is False) and not sw.get("broken"):
            sw["learned"] = True
            if self._learn(sw["net_wh"], now, self.nominal_wh(pack)):
                events.append(f"capacity counted from the inverter's minimum to full: {sw['net_wh'] / 1000:.2f} kWh")
        if self.anchor != "full":
            events.append("inverter's maximum: energy set to the capacity")
        self.energy_wh = self.usable_wh(pack, now, settings.inverter_min_soc, settings.scale_factor)
        self.bms_wh = self.energy_wh  # at the inverter's stops both are what the inverter says
        self.anchor, self.anchor_at = "full", now
        if not (sw and sw.get("from") == "full" and not sw.get("broken")):
            self.swing = {"from": "full", "net_wh": 0.0, "t": now, "broken": False, "learned": False}
        return events

    def set_bms_full(self, pack: Pack, now: float, settings: Settings) -> None:
        """Only the BMS-based energy: the usable capacity, while the inverter is stopped at its maximum."""
        self.bms_wh = self.usable_wh(pack, now, settings.inverter_min_soc, settings.scale_factor)

    def calibrate(self, pack: Pack, soc: float, now: float, settings: Settings) -> tuple[float | None, float]:
        """Set the counted energy to the BMS's own figure (soc: the pack's, brought to the inverter's scale).
        Counting goes on from there. A running swing keeps its own count, so what is learned from full to the minimum is not touched."""
        base = settings.inverter_min_soc
        old = self.energy_wh
        usable = self.usable_wh(pack, now, base, settings.scale_factor)
        self.energy_wh = usable * max(0.0, settings.scaled_soc(soc) - base) / (100.0 - base)
        self.anchor, self.anchor_at = "bms", now
        return old, self.energy_wh

    def set_empty(self, pack: Pack, now: float, settings: Settings, stop_soc: float | None = None) -> list[str]:
        """The inverter stopped at its own minimum SoC: nothing above it. Never the pack's own SoC.
        stop_soc: the inverter had raised its minimum a little and stopped there. The controller's SoC (what the
        inverter sees) at the stop then gives the energy above the usual minimum."""
        events: list[str] = []
        base = settings.inverter_min_soc
        above = 0.0
        if stop_soc is not None and stop_soc > base:
            above = self.usable_wh(pack, now, base, settings.scale_factor) * (stop_soc - base) / (100.0 - base)
        sw = self.swing
        if sw and sw.get("from") == "full" and not sw.get("learned", sw.get("ok") is False) and not sw.get("broken"):
            sw["learned"] = True
            counted = -sw["net_wh"] + above  # from full down to the usual minimum
            if self._learn(counted, now, self.nominal_wh(pack)):
                events.append(f"capacity counted from full to the inverter's minimum: {counted / 1000:.2f} kWh")
        if self.anchor != "empty":
            events.append("inverter's minimum: energy set to the minimum" if not above else
                          f"inverter's minimum raised (stopped at {stop_soc:.1f} %): energy set to {above / 1000:.2f} kWh "
                          f"above the usual minimum ({base:.0f} %)")
        self.energy_wh = above
        self.bms_wh = above
        self.anchor, self.anchor_at = "empty", now
        if not (sw and sw.get("from") == "empty" and not sw.get("broken")):
            # From the usual minimum: what lay above it at the stop counts toward the next full
            self.swing = {"from": "empty", "net_wh": above, "t": now, "broken": False, "learned": False}
        return events

    def _measure_delta(self, pack: Pack, now: float, settings: Settings, soc: float, current: float) -> list[str]:
        delta = pack.delta_mv
        if delta is None or soc <= settings.measure_soc or abs(current) >= settings.measure_current_a:
            self.delta_run = []
            return []
        if self.delta_run and now - self.delta_run[-1][0] > DELTA_GAP_S:
            self.delta_run = []  # the emulator went quiet: start the run again
        self.delta_run.append([now, delta, soc])
        span = now - self.delta_run[0][0]
        if span >= settings.measure_minutes * 60.0 and len(self.delta_run) >= 5:
            value = round(median(r[1] for r in self.delta_run), 1)
            at_soc = round(median(r[2] for r in self.delta_run), 1)
            self.delta_run = []
            if self._store_delta(value, at_soc, now):
                return [f"delta near full measured: {value:.0f} mV at {at_soc:g} %"]
        return []

    def _store_delta(self, value: float, soc: float, now: float) -> bool:
        """Keep one delta a day: the one at the highest SoC, the latest of equals. The delta grows as the pack is
        discharged from full, so a later one at a lower SoC says less. One from before the pack last slept is always
        replaced: the balancing has changed it."""
        day = _today(now)
        old = next((d for d in self.delta_daily if d["date"] == day), None)
        if old is not None and old.get("soc") is not None and soc < old["soc"]:
            woke = self.balancing_log[-1].get("end", 0.0) if self.balancing_log else 0.0
            if old.get("t", 0.0) > woke:
                return False
        self.delta_daily = [d for d in self.delta_daily if d["date"] != day]
        self.delta_daily.append({"date": day, "mv": value, "t": now, "soc": soc})
        self.delta_daily = self.delta_daily[-DAILY_KEPT:]
        return True

    def _measure_edges(self, pack: Pack, now: float, settings: Settings, soc: float, current: float) -> list[str]:
        """The live delta just before a balancing and just after it: how fast does a balancing bring it down?"""
        delta = pack.delta_mv
        near_full = delta is not None and soc > settings.measure_soc and abs(current) < settings.measure_current_a
        if self.recent_delta and now - self.recent_delta[-1][0] > DELTA_GAP_S:
            self.recent_delta = []
        if near_full:
            self.recent_delta.append([now, float(delta)])
        self.recent_delta = [r for r in self.recent_delta if now - r[0] <= EDGE_S]

        if self.wake_at is None:
            return []
        if now - self.wake_at > WAKE_WINDOW_S:
            self.wake_at, self.wake_run = None, []  # not full or not at rest after waking: the next delta at full is used
            return []
        if near_full:
            self.wake_run.append(float(delta))
        if len(self.wake_run) >= EDGE_MIN_SAMPLES and now - self.wake_at >= EDGE_S:
            value = round(median(self.wake_run), 1)
            self.wake_at, self.wake_run = None, []
            self._store_delta(value, soc, now)  # it counts for the need too, also after a short sleep
            if self.balancing_log and self.balancing_log[-1].get("delta_end") is None:
                entry = self.balancing_log[-1]
                entry["delta_end"] = value
                self._rate(entry)
                rate = entry.get("rate_mv_h")
                return [f"delta after the balancing: {value:.0f} mV" + (f" ({rate:.2f} mV/h)" if rate is not None else "")]
        return []

    @staticmethod
    def _rate(entry: dict[str, Any]) -> None:
        """mV per hour of balancing, from the best start and end values there are."""
        start = entry.get("delta_start") if entry.get("delta_start") is not None else entry.get("delta_before")
        end = entry.get("delta_end") if entry.get("delta_end") is not None else entry.get("delta_after")
        hours = entry.get("hours") or 0.0
        if start is None or end is None or not _is_balancing(entry):
            return  # in a short sleep the cells only settle: that is no balancing
        entry["rate_mv_h"] = round((start - end) / hours, 2)
        entry["done_early"] = end <= BALANCED_MV  # it may have been balanced before the time ran out: the rate is a minimum

    def _end_from_next_start(self, asleep_at: float, value: float | None) -> float | None:
        """Asleep again soon after waking, before the end value was measured: the delta just before this sleep (full and
        at rest since waking) is the end of the last balancing. Returns its rate, if it got one."""
        if value is None or not self.balancing_log:
            return None
        entry = self.balancing_log[-1]
        if entry.get("delta_end") is not None or not 0 <= asleep_at - entry.get("end", 0.0) <= WAKE_WINDOW_S:
            return None
        entry["delta_end"] = value
        self._rate(entry)
        return entry.get("rate_mv_h")

    def recommended_hours(self, delta_mv: float | None) -> dict[str, Any] | None:
        """How long the next balancing should run, from the median rate of the last sessions."""
        used = [
            e for e in self.balancing_log
            if e.get("rate_mv_h") is not None and e["rate_mv_h"] > 0 and _is_balancing(e)
        ][-RATE_SESSIONS:]
        if not used or delta_mv is None:
            return None
        rate = median(e["rate_mv_h"] for e in used)
        raw_hours = max(0.0, delta_mv - BALANCED_MV) / rate
        return {
            "hours": round(min(REC_MAX_H, max(REC_MIN_H, raw_hours)), 1),
            "raw_hours": round(raw_hours, 1),
            "rate_mv_h": round(rate, 2),
            "sessions": len(used),
            "rate_is_minimum": any(e.get("done_early") for e in used),
        }

    def _track_sleep(self, pack: Pack, now: float) -> list[str]:
        """Notice a balancing (the pack sleeping) whoever started it, and when it ends."""
        if not pack.online(now):
            return []
        if pack.sleeping and self.sleep_since is None:
            self.sleep_since = now
            fresh = [v for t, v in self.recent_delta if now - t <= EDGE_S]
            self.sleep_delta_start = round(median(fresh), 1) if len(fresh) >= EDGE_MIN_SAMPLES else None
            self.recent_delta = []
            self.wake_at, self.wake_run = None, []
            start = f", delta at the start {self.sleep_delta_start:.0f} mV" if self.sleep_delta_start is not None else ""
            lines = [f"pack asleep (balancing){start}"]
            rate = self._end_from_next_start(now, self.sleep_delta_start)
            if rate is not None:
                lines.append(f"delta after the last balancing: {self.sleep_delta_start:.0f} mV ({rate:.2f} mV/h)")
            return lines
        if not pack.sleeping and self.sleep_since is not None:
            duration = now - self.sleep_since
            self.sleep_since = None
            before = self.delta_daily[-1]["mv"] if self.delta_daily else None
            entry = {
                "start": now - duration,
                "end": now,
                "hours": round(duration / 3600, 1),
                "delta_before": before,  # the last daily delta at full before it
                "delta_start": self.sleep_delta_start,  # live, the 10 minutes before it fell asleep
                "delta_end": None,  # live, the first 10 minutes after waking (full and at rest)
                "delta_after": None,  # the first daily delta at full after it
                "rate_mv_h": None,
                "done_early": None,
            }
            self.sleep_delta_start = None
            self.wake_at, self.wake_run = now, []
            self.awake_since = now
            self.balancing_log.append(entry)
            self.balancing_log = self.balancing_log[-LOG_KEPT:]
            if duration >= MIN_BALANCING_S:
                self.last_balanced = now
                return [f"balancing ended after {duration / 3600:.1f} h"]
            return [f"pack awake again after {duration / 3600:.1f} h (too short to count as a balancing)"]
        return []

    def note_delta_after(self) -> None:
        """The first delta near full after a balancing is its result."""
        if self.balancing_log and self.balancing_log[-1].get("delta_after") is None and self.delta_daily:
            last = self.delta_daily[-1]
            if last.get("t", 0) > self.balancing_log[-1]["end"]:
                self.balancing_log[-1]["delta_after"] = last["mv"]
                if self.balancing_log[-1].get("rate_mv_h") is None:
                    self._rate(self.balancing_log[-1])  # no value right after waking: use this one

    # --- balancing need ----------------------------------------------------------------------------------------

    def need(self, settings: Settings, now: float) -> tuple[str, str]:
        """ok / watch / needed, and why."""
        since = self.last_balanced
        recent = [d["mv"] for d in self.delta_daily if since is None or d.get("t", 0.0) > since][-3:]
        if self.last_balanced is not None:
            days = (now - self.last_balanced) / 86400.0
            if days > settings.max_days_between:
                return "needed", f"{days:.0f} days since the last balancing"
        if len(recent) >= 2:
            over_needed = sum(1 for v in recent if v >= settings.needed_mv)
            over_watch = sum(1 for v in recent if v >= settings.watch_mv)
            if over_needed >= 2:
                return "needed", f"delta near full {max(recent):.0f} mV (2 of the last 3 >= {settings.needed_mv:.0f} mV)"
            if over_watch >= 2:
                return "watch", f"delta near full {max(recent):.0f} mV (2 of the last 3 >= {settings.watch_mv:.0f} mV)"
            return "ok", f"delta near full {recent[-1]:.0f} mV"
        if len(recent) == 1:
            if recent[0] >= settings.watch_mv:
                return "watch", f"one measurement so far: {recent[0]:.0f} mV"
            return "ok", f"one measurement so far: {recent[0]:.0f} mV"
        if self.last_balanced is not None:
            return "ok", "no measurement near full since the last balancing"
        return "ok", "no measurement near full yet"

    @property
    def last_delta(self) -> float | None:
        return self.delta_daily[-1]["mv"] if self.delta_daily else None
