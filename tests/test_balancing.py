from datetime import datetime, timedelta, timezone

from be_interunit_control.balancing import Forecast, find_window, parse_open_spot, parse_series
from be_interunit_control.settings import Settings

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 12, 22, 10, tzinfo=TZ)


def day_prices(start: datetime, hours: int = 48) -> list[tuple[datetime, float]]:
    """Cheap at night, expensive 17-21."""
    out = []
    t = start.replace(minute=0)
    for _ in range(hours * 2):
        h = t.hour
        price = 340.0 if 17 <= h < 21 else (180.0 if h < 7 else 230.0)
        out.append((t, price))
        t += timedelta(minutes=30)
    return out


def flat_soc(start: datetime, kwh: float, hours: int = 48) -> list[tuple[datetime, float]]:
    return [(start + timedelta(minutes=5 * i), kwh) for i in range(hours * 12)]


def test_parse_predbat_results():
    series = parse_series({"2026-12-12T00:30:00+0100": "2", "2026-12-12T00:00:00+0100": 1, "bad": "x"})
    assert [v for _, v in series] == [1.0, 2.0]
    assert series[0][0].utcoffset() == timedelta(hours=1)


def test_window_found_when_the_others_cover_the_use():
    s = Settings()
    f = Forecast(day_prices(NOW - timedelta(hours=1)), flat_soc(NOW - timedelta(hours=1), 46.0), 46.4)
    w, reason = find_window(f, NOW, pack_kwh=15.0, online_kwh=46.0, reserve_kwh=2.3, settings=s)
    assert w is not None, reason
    assert w.end - w.start == timedelta(hours=12)


def test_no_window_when_the_others_cannot_cover_the_use():
    s = Settings()
    soc = []
    t = NOW - timedelta(hours=1)
    for i in range(48 * 12):  # full, then a steady fall of 3 kWh per hour
        soc.append((t + timedelta(minutes=5 * i), max(0.0, 46.0 - 0.25 * i)))
    f = Forecast(day_prices(NOW - timedelta(hours=1)), soc, 46.4)
    w, reason = find_window(f, NOW, pack_kwh=15.0, online_kwh=46.0, reserve_kwh=2.3, settings=s)
    assert w is None
    assert "not" in reason


def test_watch_pack_only_gets_cheap_windows():
    s = Settings()
    prices = [(NOW - timedelta(hours=1) + timedelta(minutes=30 * i), 340.0 if i % 4 == 0 else 200.0) for i in range(96)]
    f = Forecast(prices, flat_soc(NOW - timedelta(hours=1), 46.0), 46.4)
    w, _ = find_window(f, NOW, 15.0, 46.0, 2.3, s, cheap_only=True)
    assert w is None
    w, _ = find_window(f, NOW, 15.0, 46.0, 2.3, s, cheap_only=False)
    assert w is not None and w.expensive_slots > 0


def test_no_window_without_prices_for_the_whole_window():
    s = Settings()
    f = Forecast(day_prices(NOW - timedelta(hours=1), hours=6), flat_soc(NOW, 46.0), 46.4)
    w, reason = find_window(f, NOW, 15.0, 46.0, 2.3, s)
    assert w is None


# NOW is Saturday 12 December 2026, 22:10. A week of prices from Monday 14 December: weekdays dearer.
MONDAY = datetime(2026, 12, 14, 0, 0, tzinfo=TZ)


def week_prices(weekday_extra: float, days: int = 8) -> list[tuple[datetime, float]]:
    out = []
    t = MONDAY
    while t < MONDAY + timedelta(days=days):
        h = t.hour
        price = 300.0 if 17 <= h < 21 else (150.0 if h < 7 else 200.0)
        out.append((t, price + (weekday_extra if t.weekday() < 5 else 0.0)))
        t += timedelta(hours=1)
    return out


def test_parse_open_spot_converts_kroner_to_ore_and_keeps_the_end():
    rates, end = parse_open_spot(
        {
            "unit": "DKK/kWh",
            "forecast": [
                {"start": "2026-12-15T01:00:00+01:00", "end": "2026-12-15T02:00:00+01:00", "price": 1.554},
                {"start": "2026-12-15T00:00:00+01:00", "end": "2026-12-15T01:00:00+01:00", "price": 1.541},
                {"start": "bad", "end": "x", "price": 1},
            ],
        }
    )
    assert [round(v, 1) for _, v in rates] == [154.1, 155.4]
    assert end == datetime(2026, 12, 15, 2, 0, tzinfo=TZ)
    assert parse_open_spot(None) == ([], None)
    entry = {"start": "2026-12-15T00:00:00+01:00", "end": "2026-12-15T01:00:00+01:00", "price": 1541}
    rates, _ = parse_open_spot({"unit": "DKK/MWh", "forecast": [entry]})
    assert round(rates[0][1], 6) == 154.1
    assert parse_open_spot({"unit": "EUR/kWh", "forecast": [entry]}) == ([], None)  # refused: Predbat's rates instead


def test_the_weekend_is_waited_for_when_clearly_cheaper():
    s = Settings()
    now = datetime(2026, 12, 14, 8, 10, tzinfo=TZ)  # Monday morning
    f = Forecast(week_prices(80.0), flat_soc(now, 46.0), 46.4, MONDAY + timedelta(days=8), "open_spot")
    w, reason = find_window(f, now, 15.0, 46.0, 2.3, s)
    assert w is not None, reason
    assert w.start.weekday() >= 5  # Saturday or Sunday
    assert w.provisional  # past Predbat's 48 hours: estimated from the same clock time
    assert w.to_dict()["others_kwh"] is not None


def test_a_far_window_is_estimated_from_the_same_clock_time():
    """Full only from 12 to 24 each day: a cheap weekend night window must not win only because it lies far ahead."""
    s = Settings()
    now = datetime(2026, 12, 14, 8, 10, tzinfo=TZ)
    soc = [(now + timedelta(minutes=5 * i), 46.0 if (now + timedelta(minutes=5 * i)).hour >= 12 else 35.0)
           for i in range(48 * 12)]
    prices = [(t, v - (60.0 if t.weekday() >= 5 and t.hour < 12 else 0.0)) for t, v in week_prices(0.0)]
    f = Forecast(prices, soc, 46.4, MONDAY + timedelta(days=8), "open_spot")
    w, reason = find_window(f, now, 15.0, 46.0, 2.3, s)
    assert w is not None, reason
    assert w.start.hour >= 12  # never a night start, near or far


def test_a_small_saving_is_not_waited_for():
    s = Settings()
    now = datetime(2026, 12, 14, 8, 10, tzinfo=TZ)
    f = Forecast(week_prices(10.0), flat_soc(now, 46.0), 46.4, MONDAY + timedelta(days=8), "open_spot")
    w, reason = find_window(f, now, 15.0, 46.0, 2.3, s)
    assert w is not None, reason
    assert w.start < now + timedelta(hours=24)
    assert not w.provisional


def test_a_needed_pack_keeps_its_deadline_but_never_closer_than_a_day():
    s = Settings()
    now = datetime(2026, 12, 14, 8, 10, tzinfo=TZ)
    f = Forecast(week_prices(80.0), flat_soc(now, 46.0), 46.4, MONDAY + timedelta(days=8), "open_spot")
    deadline = now + timedelta(days=3)
    w, _ = find_window(f, now, 15.0, 46.0, 2.3, s, deadline=deadline)
    assert w is not None and w.end <= deadline
    w, _ = find_window(f, now, 15.0, 46.0, 2.3, s, deadline=now - timedelta(days=1))  # passed
    assert w is not None and w.start <= now + timedelta(hours=24)


def test_a_forecast_that_stands_still_holds_until_the_next_point():
    # Predbat leaves out the points while the value is unchanged
    at = lambda h: NOW + timedelta(hours=h)
    f = Forecast([], [(at(0), 20.0), (at(1), 46.0), (at(9), 46.0), (at(10), 40.0)], 46.4)
    assert f.soc_at(at(8.5)) == 46.0  # 7.5 hours after the last point
    assert f.soc_at(at(-1)) is None
    assert f.soc_at(at(15)) == 40.0 and f.soc_at(at(17)) is None  # past the end: 6 hours at most

    points = f.soc_points(at(-1), at(48))
    assert points[0] == (at(0), 20.0) and points[-1] == (at(10), 40.0)
    assert all(b[0] - a[0] == timedelta(minutes=15) for a, b in zip(points, points[1:]))
    assert all(v == 46.0 for t, v in points if at(1) <= t < at(10))
    assert f.soc_points(at(2), at(3))[0] == (at(2), 46.0)  # starts inside a flat stretch
    assert f.soc_points(at(11), at(20)) == [] and Forecast([], [], None).soc_points(at(0), at(1)) == []
