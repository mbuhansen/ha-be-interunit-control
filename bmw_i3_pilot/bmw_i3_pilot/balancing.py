"""When can a pack be taken out for a balancing of at least 12 hours? Pure functions over Predbat's forecast."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

from .settings import Settings

STEP = timedelta(minutes=30)
HORIZON = timedelta(hours=24)  # look for a start this far ahead
DISCHARGE_AFTER = timedelta(hours=3)


@dataclass
class Forecast:
    """Predbat's view: import price per slot (from predbat.rates) and the predicted stored kWh (soc_kw_best)."""

    rates: list[tuple[datetime, float]]  # sorted by time, each value valid until the next
    soc_kwh: list[tuple[datetime, float]]  # sorted by time
    soc_max_kwh: float | None

    def __post_init__(self) -> None:
        self._rate_times = [p[0] for p in self.rates]
        self._soc_times = [p[0] for p in self.soc_kwh]

    def price_at(self, t: datetime) -> float | None:
        return _value_at(self.rates, self._rate_times, t, max_age=timedelta(hours=1))

    def soc_at(self, t: datetime) -> float | None:
        return _value_at(self.soc_kwh, self._soc_times, t, max_age=timedelta(hours=6))

    @property
    def rates_end(self) -> datetime | None:
        return self.rates[-1][0] + STEP if self.rates else None


def _value_at(series: list[tuple[datetime, float]], times: list[datetime], t: datetime, max_age: timedelta) -> float | None:
    if not series:
        return None
    i = bisect_right(times, t) - 1
    if i < 0:
        return None
    when, value = series[i]
    if t - when > max_age:
        return None
    return value


@dataclass
class Window:
    start: datetime
    end: datetime
    max_price: float
    threshold: float
    expensive_slots: int  # half hours above the threshold (allowed when the other packs cover them)
    drop_kwh: float  # the most the stored energy falls during the window (Predbat, scaled to our capacity)
    others_kwh: float  # what the other packs hold at the start
    ends_before_discharge: bool

    def to_dict(self) -> dict:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "max_price": round(self.max_price, 1),
            "threshold": round(self.threshold, 1),
            "expensive_slots": self.expensive_slots,
            "drop_kwh": round(self.drop_kwh, 2),
            "others_kwh": round(self.others_kwh, 2),
            "ends_before_discharge": self.ends_before_discharge,
        }


def price_threshold(forecast: Forecast, now: datetime, margin: float) -> float | None:
    """Expensive means above the median of the coming 24 hours' prices by more than the margin."""
    prices = [v for t, v in forecast.rates if now - STEP < t <= now + HORIZON]
    if len(prices) < 8:
        return None
    mid = median(prices)
    return mid + abs(mid) * margin  # also right when prices go negative


def check_window(
    forecast: Forecast,
    start: datetime,
    hours: float,
    threshold: float,
    pack_kwh: float,
    online_kwh: float,
    reserve_kwh: float,
    settings: Settings,
    cheap_only: bool = False,
    need_full: bool = True,
) -> tuple[Window | None, str]:
    """Is [start, start + hours) a good window? Returns the window or why not.

    The rule: a pack must not be out while power is expensive and the capacity is missing. So the other packs must
    cover everything Predbat expects to take out during the window (with a margin); expensive hours are then
    allowed but count against the window. cheap_only (a pack that is only 'watch') allows no expensive hour."""
    end = start + timedelta(hours=hours)
    rates_end = forecast.rates_end
    if rates_end is None or rates_end < end:
        return None, "no prices for the whole window yet"
    prices = []
    t = start
    while t < end:
        p = forecast.price_at(t)
        if p is None:
            return None, "gap in the prices"
        prices.append(p)
        t += STEP
    expensive = sum(1 for p in prices if p > threshold)
    if cheap_only and expensive:
        return None, f"expensive hours in the window ({max(prices):.0f} > {threshold:.0f})"

    soc_start = forecast.soc_at(start)
    if soc_start is None:
        return None, "no SoC forecast"
    if need_full and forecast.soc_max_kwh and soc_start < forecast.soc_max_kwh * settings.start_soc / 100.0 - 0.5:
        return None, f"the battery is not predicted full at the start ({soc_start:.1f} kWh)"

    # The most the stored energy falls below its start value during the window
    lowest = soc_start
    t = start
    while t <= end:
        s = forecast.soc_at(t)
        if s is not None:
            lowest = min(lowest, s)
        t += timedelta(minutes=15)
    scale = online_kwh / forecast.soc_max_kwh if forecast.soc_max_kwh else 1.0
    drop = max(0.0, soc_start - lowest) * scale

    # The pack goes out full: the other packs hold the rest
    others = soc_start * scale - pack_kwh
    if others - reserve_kwh < drop * (1.0 + settings.energy_margin):
        return None, f"the other packs would not cover the expected use ({others:.1f} kWh for {drop:.1f} kWh)"

    after = forecast.soc_at(end + DISCHARGE_AFTER)
    soc_end = forecast.soc_at(end)
    ends_before_discharge = after is not None and soc_end is not None and soc_end - after >= 1.0
    return Window(start, end, max(prices), threshold, expensive, drop, others, ends_before_discharge), "ok"


def find_window(
    forecast: Forecast,
    now: datetime,
    pack_kwh: float,
    online_kwh: float,
    reserve_kwh: float,
    settings: Settings,
    cheap_only: bool = False,
) -> tuple[Window | None, str]:
    """The best window starting within 24 hours: fewest expensive half hours, then ending before an evening
    discharge (the pack that comes back high is pulled down fastest then), then the earliest."""
    threshold = price_threshold(forecast, now, settings.price_margin)
    if threshold is None:
        return None, "too few prices from Predbat"
    first = now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0)  # the slot running now counts
    candidates: list[Window] = []
    last_reason = "no window found"
    t = first
    while t <= now + HORIZON:
        window, reason = check_window(
            forecast, t, settings.balancing_hours, threshold, pack_kwh, online_kwh, reserve_kwh, settings, cheap_only
        )
        if window:
            candidates.append(window)
        else:
            last_reason = reason
        t += STEP
    if not candidates:
        return None, last_reason
    best = min(candidates, key=lambda w: (w.expensive_slots, not w.ends_before_discharge, w.start))
    return best, "ok"


def parse_series(results: dict | None) -> list[tuple[datetime, float]]:
    """Predbat's 'results' attribute: {iso time: value}."""
    out: list[tuple[datetime, float]] = []
    if not isinstance(results, dict):
        return out
    for key, value in results.items():
        try:
            when = datetime.fromisoformat(str(key))
            out.append((when if when.tzinfo else when.astimezone(), float(value)))
        except (TypeError, ValueError):
            continue
    out.sort(key=lambda p: p[0])
    return out
