"""What is learned about one pack over time: its usable capacity, the energy in it, the cell delta near full and its
balancings. Pure logic: time comes in as an argument, so it can be tested without waiting."""

from __future__ import annotations

from datetime import datetime
from statistics import median
from typing import Any

from .pack import Pack
from .settings import Settings

DELTA_GAP_S = 120.0  # samples further apart than this do not belong to one measurement
NOMINAL_WH = 22040.0  # what a BMW i3 94Ah BMS reports as total capacity, the same on every pack
CAP_MIN_WH, CAP_MAX_WH = 8000.0, 24000.0  # a learned capacity outside this is a measuring error
MAX_GAP_S = 120.0  # longer without data: do not integrate across the gap
BMS_SAMPLE_EVERY_S = 300.0
BMS_SAMPLES_KEPT = 288  # one day of 5-minute samples
LEARN_WEIGHT = 0.2
MIN_SWING_PCT = 50.0
REST_A = 3.0
REST_S = 600.0
DAILY_KEPT = 60
LOG_KEPT = 30
MIN_BALANCING_S = 6 * 3600  # a sleep this long counts as a balancing


def _today(now: float) -> str:
    return datetime.fromtimestamp(now).strftime("%Y-%m-%d")


class PackModel:
    def __init__(self, state: dict[str, Any] | None = None) -> None:
        s = state or {}
        self.bms_ratio: list[float] = list(s.get("bms_ratio", []))
        self.bms_sample_at: float = s.get("bms_sample_at", 0.0)
        self.learned_wh: float | None = s.get("learned_wh")
        self.learned_n: int = s.get("learned_n", 0)
        self.learned_at: float | None = s.get("learned_at")
        self.energy_wh: float | None = s.get("energy_wh")
        self.anchor: str | None = s.get("anchor")  # "soc" (first guess), "full", "empty"
        self.anchor_at: float | None = s.get("anchor_at")
        self.swing: dict[str, Any] | None = s.get("swing")  # energy counted since the last anchor
        self.delta_run: list[list[float]] = []  # not kept over a restart: old samples must not mix with new
        self.delta_daily: list[dict[str, Any]] = list(s.get("delta_daily", []))
        self.last_balanced: float | None = s.get("last_balanced")
        self.balancing_log: list[dict[str, Any]] = list(s.get("balancing_log", []))
        self.sleep_since: float | None = s.get("sleep_since")
        self.rest_since: float | None = None
        self.last_t: float | None = None
        self.last_p: float | None = None
        self.charged_wh: float = s.get("charged_wh", 0.0)  # raw DC totals, for display
        self.discharged_wh: float = s.get("discharged_wh", 0.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bms_ratio": self.bms_ratio,
            "bms_sample_at": self.bms_sample_at,
            "learned_wh": self.learned_wh,
            "learned_n": self.learned_n,
            "learned_at": self.learned_at,
            "energy_wh": self.energy_wh,
            "anchor": self.anchor,
            "anchor_at": self.anchor_at,
            "swing": self.swing,
            "delta_daily": self.delta_daily,
            "last_balanced": self.last_balanced,
            "balancing_log": self.balancing_log,
            "sleep_since": self.sleep_since,
            "charged_wh": self.charged_wh,
            "discharged_wh": self.discharged_wh,
        }

    # --- capacity ----------------------------------------------------------------------------------------------

    @property
    def bms_estimate_wh(self) -> float | None:
        return median(self.bms_ratio) if len(self.bms_ratio) >= 3 else None

    def capacity(self, pack: Pack | None = None) -> tuple[float, str]:
        """Usable capacity in Wh and where it comes from: learned, bms, soh or nominal."""
        if self.learned_wh:
            return self.learned_wh, "learned"
        if self.bms_estimate_wh:
            return self.bms_estimate_wh, "bms"
        if pack is not None and pack.soh:
            return NOMINAL_WH * pack.soh / 100.0, "soh"
        return NOMINAL_WH, "nominal"

    def _learn(self, cap_wh: float, now: float) -> bool:
        if not (CAP_MIN_WH <= cap_wh <= CAP_MAX_WH):
            return False
        self.learned_wh = cap_wh if self.learned_wh is None else (1 - LEARN_WEIGHT) * self.learned_wh + LEARN_WEIGHT * cap_wh
        self.learned_n += 1
        self.learned_at = now
        return True

    # --- the step on every /info -------------------------------------------------------------------------------

    def step(self, pack: Pack, now: float, settings: Settings) -> list[str]:
        """Take one /info into account. Returns messages for the event log."""
        events: list[str] = []
        events += self._track_sleep(pack, now)
        if not pack.usable(now):
            # No counting across a gap or over frozen values; a measuring run is broken off.
            self.last_t = self.last_p = None
            self.rest_since = None
            self.delta_run = []
            return events

        cap, _ = self.capacity(pack)
        soc = pack.soc or 0.0
        current = pack.current or 0.0
        power = pack.power or 0.0

        if self.energy_wh is None:
            self.energy_wh = cap * soc / 100.0
            self.anchor, self.anchor_at = "soc", now

        # Integrate the pack's own DC power (trapezoid), charged energy counted with its efficiency
        if self.last_t is not None and self.last_p is not None and 0 < now - self.last_t <= MAX_GAP_S:
            dwh = (self.last_p + power) / 2.0 * (now - self.last_t) / 3600.0
            if dwh > 0:
                self.charged_wh += dwh
                stored = dwh * settings.charge_efficiency
            else:
                self.discharged_wh += -dwh
                stored = dwh
            self.energy_wh += stored
            if self.swing is not None:
                self.swing["net_wh"] += stored
        self.last_t, self.last_p = now, power
        self.energy_wh = max(0.0, min(self.energy_wh, cap * 1.05))

        # Rest: a near-zero current for a while (voltage-based SoC is trustworthy then)
        if abs(current) < REST_A:
            self.rest_since = self.rest_since or now
        else:
            self.rest_since = None

        # A BMS-based capacity sample now and then
        remaining = pack.remaining_wh
        if remaining and 30.0 <= soc <= 95.0 and now - self.bms_sample_at >= BMS_SAMPLE_EVERY_S:
            self.bms_ratio.append(remaining / (soc / 100.0))
            self.bms_ratio = self.bms_ratio[-BMS_SAMPLES_KEPT:]
            self.bms_sample_at = now

        events += self._anchors(pack, now, settings, cap, soc, current)
        events += self._measure_delta(pack, now, settings, soc, current)
        return events

    def _anchors(self, pack: Pack, now: float, settings: Settings, cap: float, soc: float, current: float) -> list[str]:
        events: list[str] = []
        cell_max = pack.cell_max_v or 0.0
        cell_min = pack.cell_min_v or 9.0
        full = cell_max >= settings.full_cell_v and abs(current) < settings.full_current_a and soc >= 95.0
        empty = cell_min <= settings.empty_cell_v or soc <= 3.0

        if full:
            if self.swing and self.swing.get("from") == "empty" and not self.swing.get("learned"):
                span = 100.0 - self.swing["soc"]
                if span >= MIN_SWING_PCT and self._learn(self.swing["net_wh"] / (span / 100.0), now):
                    events.append(f"capacity learned from empty to full: {self.learned_wh / 1000:.2f} kWh")
            if self.anchor != "full":
                events.append("full: energy set to the capacity")
            cap, _ = self.capacity(pack)
            self.energy_wh = cap
            self.anchor, self.anchor_at = "full", now
            self.swing = {"from": "full", "soc": 100.0, "net_wh": 0.0, "t": now, "learned": False}
        elif empty:
            if self.swing and self.swing.get("from") == "full" and not self.swing.get("learned"):
                span = 100.0 - soc
                if span >= MIN_SWING_PCT and self._learn(-self.swing["net_wh"] / (span / 100.0), now):
                    events.append(f"capacity learned from full to empty: {self.learned_wh / 1000:.2f} kWh")
            cap, _ = self.capacity(pack)
            if self.anchor != "empty":
                events.append("empty: energy set from the SoC")
            self.energy_wh = cap * soc / 100.0
            self.anchor, self.anchor_at = "empty", now
            self.swing = {"from": "empty", "soc": soc, "net_wh": 0.0, "t": now, "learned": False}
        elif (
            self.swing
            and self.swing.get("from") == "full"
            and not self.swing.get("learned")
            and pack.soc_havrla is not None
            and self.rest_since is not None
            and now - self.rest_since >= REST_S
        ):
            # Down from full and resting: the voltage-based (Havrla) SoC does not drift like the BMS SoC
            span = 100.0 - pack.soc_havrla
            if span >= MIN_SWING_PCT and self.swing["net_wh"] < 0:
                if self._learn(-self.swing["net_wh"] / (span / 100.0), now):
                    events.append(f"capacity learned from full to {pack.soc_havrla:.0f} % at rest: {self.learned_wh / 1000:.2f} kWh")
                self.swing["learned"] = True
        return events

    def _measure_delta(self, pack: Pack, now: float, settings: Settings, soc: float, current: float) -> list[str]:
        delta = pack.delta_mv
        if delta is None or soc <= settings.measure_soc or abs(current) >= settings.measure_current_a:
            self.delta_run = []
            return []
        if self.delta_run and now - self.delta_run[-1][0] > DELTA_GAP_S:
            self.delta_run = []  # the emulator went quiet: start the run again
        self.delta_run.append([now, delta])
        span = now - self.delta_run[0][0]
        if span >= settings.measure_minutes * 60.0 and len(self.delta_run) >= 5:
            value = round(median(v for _, v in self.delta_run), 1)
            self.delta_run = []
            day = _today(now)
            self.delta_daily = [d for d in self.delta_daily if d["date"] != day]
            self.delta_daily.append({"date": day, "mv": value, "t": now})
            self.delta_daily = self.delta_daily[-DAILY_KEPT:]
            return [f"delta near full measured: {value:.0f} mV"]
        return []

    def _track_sleep(self, pack: Pack, now: float) -> list[str]:
        """Notice a balancing (the pack sleeping) whoever started it, and when it ends."""
        if not pack.online(now):
            return []
        if pack.sleeping and self.sleep_since is None:
            self.sleep_since = now
            return ["pack asleep (balancing)"]
        if not pack.sleeping and self.sleep_since is not None:
            duration = now - self.sleep_since
            self.sleep_since = None
            before = self.delta_daily[-1]["mv"] if self.delta_daily else None
            entry = {"start": now - duration, "end": now, "hours": round(duration / 3600, 1), "delta_before": before, "delta_after": None}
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
