from datetime import datetime, timedelta, timezone

from be_interunit_control.balancing import Forecast, find_window, parse_series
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
