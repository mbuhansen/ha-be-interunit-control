from be_interunit_control.model import NOMINAL_WH, PackModel
from be_interunit_control.pack import Pack
from be_interunit_control.settings import Settings

from helpers import info

T0 = 1_800_000_000.0


def make(payload, t=T0):
    p = Pack("battery-emulator-31ec")
    p.update_status("online")
    p.update_info(payload, t)
    return p


def test_cells_valid_filters_glitches():
    assert make(info()).cells_valid
    assert not make(info(cell_min=2.0, cell_max=3.867)).cells_valid  # the 1867 mV glitch
    assert not make(info(cell_min=3.7, cell_max=3.7)).cells_valid  # boot default
    assert not make(info(cell_min=3.5, cell_max=3.9)).cells_valid  # 400 mV is not real


def test_sleeping_pack_is_not_used():
    s = Settings()
    m = PackModel()
    p = make(info(balancing="Active"))
    m.step(p, T0, s)
    assert m.energy_wh is None  # nothing counted on frozen values
    assert m.sleep_since == T0


def test_capacity_falls_back_soh_then_bms():
    m = PackModel()
    p = make(info(soh=80))
    assert m.capacity(p) == (NOMINAL_WH * 0.8, "soh")
    s = Settings()
    t = T0
    for _ in range(3):
        p.update_info(info(soc=78, remaining=11700), t)
        m.step(p, t, s)
        t += 301
    cap, source = m.capacity(p)
    assert source == "bms"
    assert abs(cap - 11700 / 0.78) < 1


def test_energy_integrates_power_with_efficiency():
    s = Settings()
    m = PackModel()
    p = make(info(soc=50, current=10, power=4000))
    m.step(p, T0, s)
    start = m.energy_wh
    p.update_info(info(soc=50, current=10, power=4000), T0 + 60)
    m.step(p, T0 + 60, s)
    # 4 kW for one minute = 66.7 Wh charged, 96 % of it stored
    assert abs((m.energy_wh - start) - 4000 / 60 * 0.96) < 0.01
    p.update_info(info(soc=50, current=-10, power=-4000), T0 + 120)
    m.step(p, T0 + 120, s)  # the trapezoid averages +4000 and -4000: nothing


def test_no_integration_across_a_gap():
    s = Settings()
    m = PackModel()
    p = make(info(soc=50, power=4000, current=10))
    m.step(p, T0, s)
    e = m.energy_wh
    p.update_info(info(soc=50, power=4000, current=10), T0 + 600)
    m.step(p, T0 + 600, s)
    assert m.energy_wh == e


def test_full_anchor_sets_energy_to_capacity():
    s = Settings()
    m = PackModel()
    p = make(info(soc=97, cell_max=4.12, cell_min=4.10, current=0.5, soh=80))
    m.step(p, T0, s)
    assert m.anchor == "full"
    assert m.energy_wh == m.capacity(p)[0]


def test_capacity_learned_from_full_to_rest_with_havrla():
    s = Settings()
    m = PackModel()
    p = make(info(soc=98, cell_max=4.12, cell_min=4.10, current=0.5, soh=80))
    m.step(p, T0, s)
    t = T0
    # discharge 9 kWh in 60 one-minute steps of -9 kW
    for _ in range(60):
        t += 60
        p.update_info(info(soc=60, current=-25, power=-9000, cell_max=3.80, cell_min=3.79), t)
        m.step(p, t, s)
    # rest 11 minutes; Havrla says 40 %
    for _ in range(12):
        t += 60
        p.update_info(info(soc=60, current=0.0, power=0, cell_max=3.80, cell_min=3.79, havrla=40.0), t)
        m.step(p, t, s)
    assert m.learned_wh is not None
    # ~9000 Wh over 60 % = 15 kWh (the first step after the anchor is a half step)
    assert 14500 < m.learned_wh < 15200


def test_delta_measured_only_near_full_at_rest():
    s = Settings()
    m = PackModel()
    p = make(info(soc=80, cell_min=4.0, cell_max=4.03))
    t = T0
    for _ in range(15):
        p.update_info(info(soc=80, cell_min=4.0, cell_max=4.03), t)
        m.step(p, t, s)
        t += 60
    assert m.delta_daily == []  # SoC too low
    for _ in range(12):
        p.update_info(info(soc=93, cell_min=4.10, cell_max=4.118), t)
        m.step(p, t, s)
        t += 60
    assert len(m.delta_daily) == 1
    assert m.delta_daily[0]["mv"] == 18.0


def test_need_levels():
    s = Settings()
    m = PackModel()
    assert m.need(s, T0)[0] == "ok"
    m.delta_daily = [{"date": "a", "mv": 12}]
    assert m.need(s, T0)[0] == "watch"
    m.delta_daily = [{"date": "a", "mv": 16}, {"date": "b", "mv": 9}, {"date": "c", "mv": 17}]
    assert m.need(s, T0)[0] == "needed"
    m.delta_daily = [{"date": "a", "mv": 11}, {"date": "b", "mv": 12}, {"date": "c", "mv": 8}]
    assert m.need(s, T0)[0] == "watch"
    m.delta_daily = [{"date": "a", "mv": 5}, {"date": "b", "mv": 6}]
    m.last_balanced = T0 - 91 * 86400
    assert m.need(s, T0)[0] == "needed"


def test_balancing_is_logged_when_the_pack_wakes():
    s = Settings()
    m = PackModel()
    p = make(info(balancing="Active"))
    m.step(p, T0, s)
    p.update_info(info(balancing="Ready"), T0 + 13 * 3600)
    m.step(p, T0 + 13 * 3600, s)
    assert m.last_balanced == T0 + 13 * 3600
    assert m.balancing_log[-1]["hours"] == 13.0


def _feed(m, p, s, t, minutes, **kw):
    for _ in range(minutes):
        p.update_info(info(**kw), t)
        m.step(p, t, s)
        t += 60
    return t


def test_balancing_rate_from_the_live_delta_before_and_after():
    s = Settings()
    m = PackModel()
    p = make(info(soc=96, cell_min=4.10, cell_max=4.130))
    t = _feed(m, p, s, T0, 10, soc=96, cell_min=4.10, cell_max=4.130)  # 30 mV just before
    t = _feed(m, p, s, t, 12 * 60, soc=96, cell_min=4.10, cell_max=4.130, balancing="Active", bms="STANDBY")
    assert m.balancing_log == []
    t = _feed(m, p, s, t, 11, soc=96, cell_min=4.11, cell_max=4.116)  # 6 mV after waking
    e = m.balancing_log[-1]
    assert e["delta_start"] == 30.0 and e["delta_end"] == 6.0
    assert e["rate_mv_h"] == 2.0 and e["done_early"] is False
    rec = m.recommended_hours(40.0)
    assert rec["rate_mv_h"] == 2.0 and rec["raw_hours"] == 17.5 and rec["hours"] == 17.5


def test_rate_falls_back_to_the_daily_values_and_marks_done_early():
    m = PackModel()
    m.balancing_log = [{"start": T0, "end": T0 + 12 * 3600, "hours": 12.0, "delta_before": 28.0, "delta_start": None,
                        "delta_end": None, "delta_after": None, "rate_mv_h": None, "done_early": None}]
    m.delta_daily = [{"date": "x", "mv": 4.0, "t": T0 + 13 * 3600}]
    m.note_delta_after()
    e = m.balancing_log[-1]
    assert e["rate_mv_h"] == 2.0 and e["done_early"] is True
    rec = m.recommended_hours(8.0)
    assert rec["hours"] == 12.0 and rec["rate_is_minimum"] is True
    assert PackModel().recommended_hours(20.0) is None


def _full_charge(m, s, t, remaining, soc=97.0):
    p = make(info(soc=soc, cell_min=4.09, cell_max=4.11, current=0.5, remaining=remaining), t)
    m.step(p, t, s)
    return p


def test_capacity_measured_at_full_needs_two_that_agree_and_is_held():
    s = Settings()
    m = PackModel()
    p = _full_charge(m, s, T0, remaining=14550)  # 15.0 kWh
    assert m.capacity(p, T0)[1] != "full"  # one reading alone does not count
    _full_charge(m, s, T0 + 600, remaining=14600)  # the same full charge: updated, not a second reading
    assert len(m.cap_readings) == 1
    _full_charge(m, s, T0 + 86400, remaining=14700)  # the next day, within 3 %
    cap, src = m.capacity(p, T0 + 86400)
    assert src == "full" and abs(cap - 14700 / 0.97) < 1
    _full_charge(m, s, T0 + 2 * 86400, remaining=21000)  # a stray high reading: no partner, ignored
    assert abs(m.capacity(p, T0 + 2 * 86400)[0] - 14700 / 0.97) < 1
    _full_charge(m, s, T0 + 3 * 86400, remaining=14000)  # lower: the max is held
    assert abs(m.capacity(p, T0 + 3 * 86400)[0] - 14700 / 0.97) < 1


def test_held_capacity_follows_ageing_down_after_180_days():
    m = PackModel()
    day = 86400
    m.cap_readings = [
        {"t": T0, "wh": 15000.0, "src": "full"},
        {"t": T0 + day, "wh": 14950.0, "src": "full"},
        {"t": T0 + 150 * day, "wh": 14500.0, "src": "full"},
        {"t": T0 + 151 * day, "wh": 14480.0, "src": "counted"},
    ]
    assert m.held_capacity(T0 + 170 * day)["wh"] == 15000.0
    held = m.held_capacity(T0 + 200 * day)  # the first two are older than 180 days now
    assert held["wh"] == 14500.0 and held["src"] == "full"
