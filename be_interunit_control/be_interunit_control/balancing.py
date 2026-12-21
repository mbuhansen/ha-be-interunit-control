"""When can a pack be taken out for a balancing of at least 12 hours? Pure functions over the price forecast
(Open Spot Forecast, 7 days, or Predbat's rates) and Predbat's forecast of the stored energy (48 hours)."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import fmean, median

from .settings import Settings

STEP = timedelta(minutes=30)
HORIZON = timedelta(hours=24)  # the threshold: the median of this long
DISCHARGE_AFTER = timedelta(hours=3)


@dataclass
class Forecast:
    """Import price per slot in øre/kWh and Predbat's predicted stored kWh (soc_kw_best)."""

    rates: list[tuple[datetime, float]]  # sorted by time, each value valid until the next
    soc_kwh: list[tuple[datetime, float]]  # sorted by time
    soc_max_kwh: float | None
    rates_until: datetime | None = None  # the end of the last price slot; None: the last start + STEP
    price_source: str = "predbat"

    def __post_init__(self) -> None:
        self._rate_times = [p[0] for p in self.rates]
        self._soc_times = [p[0] for p in self.soc_kwh]

    def price_at(self, t: datetime) -> float | None:
        if self.rates_until is not None and t >= self.rates_until:
            return None
        return _value_at(self.rates, self._rate_times, t, max_age=timedelta(hours=1))

    def soc_at(self, t: datetime) -> float | None:
        """Predbat leaves out points while the value stands still: it holds until the next one, however long."""
        ended = self.soc_end is not None and t > self.soc_end
        return _value_at(self.soc_kwh, self._soc_times, t, max_age=timedelta(hours=6) if ended else None)

    def soc_points(self, start: datetime, end: datetime, step: timedelta = timedelta(minutes=15)) -> list[tuple[datetime, float]]:
        """The forecast of the stored energy for the chart: a point each step, also where Predbat left them out."""
        if not self.soc_kwh:
            return []
        t = max(start, self.soc_kwh[0][0])
        last = min(end, self.soc_kwh[-1][0])
        out: list[tuple[datetime, float]] = []
        while t < last:
            out.append((t, self.soc_at(t)))
            t += step
        if out or t == last:
            out.append((last, self.soc_at(last)))
        return out

    @property
    def rates_end(self) -> datetime | None:
        if self.rates_until is not None:
            return self.rates_until
        return self.rates[-1][0] + STEP if self.rates else None

    @property
    def soc_end(self) -> datetime | None:
        """How far Predbat's forecast of the stored energy reaches: past it a window is only provisional."""
        return self.soc_kwh[-1][0] if self.soc_kwh else None


def next_charge(forecast: Forecast, now: datetime, within: timedelta, rise_kwh: float) -> tuple[datetime, float] | None:
    """When the stored energy starts to rise by more than rise_kwh, if that is within this time, and how much is used
    before it. Only the change counts: the level also holds the packs that wait to come in."""
    step = timedelta(minutes=5)
    first = lowest = None
    low_at = t = now
    while t <= now + within + timedelta(hours=1):  # a charge that starts late still has to show its rise
        value = forecast.soc_at(t)
        if value is not None:
            if first is None:
                first = value
            if lowest is None or value <= lowest:
                lowest, low_at = value, t
                if t > now + within:
                    return None
            elif value - lowest > rise_kwh:
                return low_at, first - lowest
        t += step
    return None


def _value_at(series: list[tuple[datetime, float]], times: list[datetime], t: datetime, max_age: timedelta | None) -> float | None:
    if not series:
        return None
    i = bisect_right(times, t) - 1
    if i < 0:
        return None
    when, value = series[i]
    if max_age is not None and t - when > max_age:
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
    mean_price: float = 0.0
    provisional: bool = False  # past Predbat's forecast of the stored energy: estimated from the same clock time

    def to_dict(self) -> dict:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "max_price": round(self.max_price, 1),
            "mean_price": round(self.mean_price, 1),
            "threshold": round(self.threshold, 1),
            "expensive_slots": self.expensive_slots,
            "drop_kwh": round(self.drop_kwh, 2),
            "others_kwh": round(self.others_kwh, 2),
            "ends_before_discharge": self.ends_before_discharge,
            "provisional": self.provisional,
        }


def price_threshold(forecast: Forecast, now: datetime, margin: float) -> float | None:
    """Expensive means above the median of the coming 24 hours' prices by more than the margin."""
    times = forecast._rate_times
    lo = bisect_right(times, now - STEP)
    hi = bisect_right(times, now + HORIZON)
    prices = [v for _, v in forecast.rates[lo:hi]]
    if len(prices) < 8:
        return None
    mid = median(prices)
    return mid + abs(mid) * margin  # also right when prices go negative


def _window_prices(forecast: Forecast, start: datetime, end: datetime) -> tuple[list[float] | None, str]:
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
    return prices, "ok"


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
    provisional_ok: bool = False,
) -> tuple[Window | None, str]:
    """Is [start, start + hours) a good window? Returns the window or why not.

    The rule: a pack must not be out while power is expensive and the capacity is missing. So the other packs must
    cover everything Predbat expects to take out during the window (with a margin); expensive hours are then
    allowed but count against the window. cheap_only (a pack that is only 'watch') allows no expensive hour.
    provisional_ok: a window that ends past Predbat's forecast of the stored energy comes back provisional. Its
    stored energy is taken from the same clock time a whole number of days earlier in the forecast (the day's
    pattern repeats: full in the afternoon, low at dawn), so a night window is not counted as full only because it
    lies far ahead. It is checked for real once the forecast reaches it, and it is never started."""
    end = start + timedelta(hours=hours)
    prices, reason = _window_prices(forecast, start, end)
    if prices is None:
        return None, reason
    expensive = sum(1 for p in prices if p > threshold)
    if cheap_only and expensive:
        return None, f"expensive hours in the window ({max(prices):.0f} > {threshold:.0f})"
    mean_price = fmean(prices)

    shift = timedelta(0)
    provisional = False
    soc_end_at = forecast.soc_end
    if provisional_ok and (soc_end_at is None or soc_end_at < end):
        found = _pattern_shift(forecast, start, end)
        if found is None:
            return None, "no SoC forecast to estimate the window from"
        shift, provisional = found, True

    def soc(t: datetime) -> float | None:
        return forecast.soc_at(t - shift)

    soc_start = soc(start)
    if soc_start is None:
        return None, "no SoC forecast"
    if need_full and forecast.soc_max_kwh and soc_start < forecast.soc_max_kwh * settings.start_soc / 100.0 - 0.5:
        return None, f"the battery is not predicted full at the start ({soc_start:.1f} kWh)"

    # The most the stored energy falls below its start value during the window
    lowest = soc_start
    t = start
    while t <= end:
        s = soc(t)
        if s is not None:
            lowest = min(lowest, s)
        t += timedelta(minutes=15)
    scale = online_kwh / forecast.soc_max_kwh if forecast.soc_max_kwh else 1.0
    drop = max(0.0, soc_start - lowest) * scale

    # The pack goes out full: the other packs hold the rest
    others = soc_start * scale - pack_kwh
    if others - reserve_kwh < drop * (1.0 + settings.energy_margin):
        return None, f"the other packs would not cover the expected use ({others:.1f} kWh for {drop:.1f} kWh)"

    after = soc(end + DISCHARGE_AFTER)
    soc_end = soc(end)
    ends_before_discharge = after is not None and soc_end is not None and soc_end - after >= 1.0
    return Window(start, end, max(prices), threshold, expensive, drop, others, ends_before_discharge, mean_price, provisional), "ok"


def _pattern_shift(forecast: Forecast, start: datetime, end: datetime) -> timedelta | None:
    """The fewest whole days back that put [start, end] inside Predbat's forecast of the stored energy, or None."""
    if not forecast.soc_kwh:
        return None
    first, last = forecast.soc_kwh[0][0], forecast.soc_kwh[-1][0]
    days = 1
    while start - timedelta(days=days) >= first:
        if end - timedelta(days=days) <= last:
            return timedelta(days=days)
        days += 1
    return None


def find_window(
    forecast: Forecast,
    now: datetime,
    pack_kwh: float,
    online_kwh: float,
    reserve_kwh: float,
    settings: Settings,
    cheap_only: bool = False,
    deadline: datetime | None = None,
) -> tuple[Window | None, str]:
    """The window to plan, starting within settings.plan_days (and ending by the deadline, if any).

    Prices are often lowest at the weekend, so the whole forecast is searched: the cheapest window (by its mean
    price) sets the bar, and the earliest window no more than settings.defer_margin above it is where the plan goes;
    a later day must be clearly cheaper to be waited for, as the forecast's error grows with the days. Within the
    24 hours from there the old rule picks: fewest expensive half hours, then ending before an evening discharge
    (the pack that comes back high is pulled down fastest then), then the cheapest, then the earliest.

    A deadline (a pack that needs it) is kept, but never closer than 24 hours: past it, the best of the next day."""
    hours = settings.balancing_hours
    first = now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0)  # the slot running now counts
    last = now + timedelta(days=settings.plan_days)
    if deadline is not None:
        last = min(last, max(deadline - timedelta(hours=hours), now + HORIZON))
    candidates: list[Window] = []
    last_reason = "too few prices"
    first_reason: str | None = None
    # Near the end of the prices the 24 hours after a start would be mostly the window itself: use the last full day
    last_full_day = forecast.rates_end - HORIZON if forecast.rates_end else None
    t = first
    while t <= last:
        basis = min(t, last_full_day) if last_full_day is not None and last_full_day > first else t
        threshold = price_threshold(forecast, basis, settings.price_margin)
        if threshold is not None:
            window, reason = check_window(
                forecast, t, hours, threshold, pack_kwh, online_kwh, reserve_kwh, settings, cheap_only, provisional_ok=True
            )
            if window:
                candidates.append(window)
            elif first_reason is None and not reason.startswith(("no prices", "gap")):
                first_reason = reason  # why the nearest windows fail tells more than the end of the prices
            else:
                last_reason = reason
        t += STEP
    if not candidates:
        return None, first_reason or last_reason
    bar = min(w.mean_price for w in candidates) + settings.defer_margin
    eligible = [w for w in candidates if w.mean_price <= bar]
    earliest = min(w.start for w in eligible)
    pool = [w for w in eligible if w.start < earliest + HORIZON]
    best = min(pool, key=lambda w: (w.expensive_slots, not w.ends_before_discharge, w.mean_price, w.start))
    return best, "ok"


def parse_open_spot(response: dict | None) -> tuple[list[tuple[datetime, float]], datetime | None]:
    """open_spot_forecast.get_forecast's response: {"unit": "DKK/kWh", "forecast": [{"start", "end", "price"}]}.
    Returns the prices in øre/kWh (Predbat's unit: what the thresholds and the UI use) and the end of the last slot."""
    out: list[tuple[datetime, float]] = []
    end: datetime | None = None
    if not isinstance(response, dict) or not isinstance(response.get("forecast"), list):
        return out, None
    # Øre/kWh is Predbat's unit and what the margins are set in. Kroner per kWh or MWh are converted; anything else
    # (another currency's cents, an unknown unit) is refused, and Predbat's rates are used instead.
    unit = str(response.get("unit") or "").lower().replace(" ", "")
    if unit in ("øre/kwh", "ore/kwh"):
        factor = 1.0
    elif unit in ("dkk/kwh", "kr/kwh"):
        factor = 100.0
    elif unit in ("dkk/mwh", "kr/mwh"):
        factor = 0.1
    else:
        return out, None
    for entry in response["forecast"]:
        try:
            start = datetime.fromisoformat(str(entry["start"]))
            stop = datetime.fromisoformat(str(entry["end"]))
            price = float(entry["price"]) * factor
        except (KeyError, TypeError, ValueError):
            continue
        if start.tzinfo is None or stop.tzinfo is None:
            continue
        out.append((start, price))
        end = stop if end is None or stop > end else end
    out.sort(key=lambda p: p[0])
    return out, end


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
