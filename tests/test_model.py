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


def test_energy_integrates_power_one_to_one():
    s = Settings()
    m = PackModel()
    p = make(info(soc=50, current=10, power=4000))
    m.step(p, T0, s)
    start = m.energy_wh
    p.update_info(info(soc=50, current=10, power=4000), T0 + 60)
    m.step(p, T0 + 60, s)
    # 4 kW for one minute = 66.7 Wh: no loss, that is Predbat's
    assert abs((m.energy_wh - start) - 4000 / 60) < 0.01
    p.update_info(info(soc=50, current=-10, power=-4000), T0 + 120)
    m.step(p, T0 + 120, s)  # the trapezoid averages +4000 and -4000: nothing


def test_short_gaps_are_counted_long_ones_are_not():
    s = Settings()
    m = PackModel()
    p = make(info(soc=50, power=4000, current=10))
    m.step(p, T0, s)
    e = m.energy_wh
    p.update_info(info(soc=50, power=4000, current=10), T0 + 300)
    m.step(p, T0 + 300, s)  # 5 minutes without data: counted with the mean power
    assert abs(m.energy_wh - e - 4000 * 300 / 3600) < 0.01
    e = m.energy_wh
    p.update_info(info(soc=50, power=4000, current=10), T0 + 1000)
    m.step(p, T0 + 1000, s)
    assert m.energy_wh == e


def test_first_guess_counts_from_the_inverters_minimum():
    s = Settings()
    m = PackModel()
    p = make(info(soc=52.5, soh=80))
    m.step(p, T0, s)
    usable = m.usable_wh(p)
    assert abs(usable - m.capacity(p)[0] * 0.95) < 0.01  # above the inverter's 5 %
    assert m.anchor == "soc" and abs(m.energy_wh - usable * 0.5) < 0.01  # (52.5 - 5) / 95


def test_full_is_set_by_the_inverters_stop_not_the_cells():
    s = Settings()
    m = PackModel()
    p = make(info(soc=80, cell_max=4.12, cell_min=4.10, current=0.5, soh=80))
    m.step(p, T0, s)
    assert m.anchor == "soc"  # 4.1 V is reached at 90 % too: the cells are no sign of full
    m.set_full(p, T0, s)
    assert m.anchor == "full" and m.energy_wh == m.usable_wh(p)



def discharge(m, p, s, t, steps, power=-9000.0, soc=60):
    for _ in range(steps):
        t += 60
        p.update_info(info(soc=soc, current=power / 380, power=power, cell_max=3.80, cell_min=3.79), t)
        m.step(p, t, s)
    return t


def test_capacity_counted_from_full_to_the_inverters_minimum_with_a_charge_between():
    s = Settings()
    m = PackModel()
    p = make(info(soc=98, cell_max=4.12, cell_min=4.10, current=0.5, soh=80))
    m.step(p, T0, s)
    m.set_full(p, T0, s)
    t = discharge(m, p, s, T0, 60)  # ~9 kWh out
    t = discharge(m, p, s, t, 20, power=3000.0)  # 1 kWh in
    t = discharge(m, p, s, t, 50)  # 7.5 kWh out
    m.set_empty(p, t, s)
    assert m.energy_wh == 0 and m.anchor == "empty"
    cap, src = m.capacity(p, t)
    assert src == "counted"
    assert 15200 < m.usable_wh(p, t) < 15700
    assert abs(cap * 0.95 - m.usable_wh(p, t)) < 0.01  # Predbat's scale: the 5 % below the minimum added


def test_capacity_counted_from_the_minimum_to_full():
    s = Settings()
    m = PackModel()
    p = make(info(soc=10, soh=80))
    m.step(p, T0, s)
    m.set_empty(p, T0, s)
    t = discharge(m, p, s, T0, 100, power=10000.0)  # 16.7 kWh in
    t += 60
    p.update_info(info(soc=99, cell_max=4.12, cell_min=4.10, current=0.5, power=200), t)
    m.step(p, t, s)
    m.set_full(p, t, s)
    assert m.capacity(p, t)[1] == "counted" and 16500 < m.usable_wh(p, t) < 16900


def test_a_long_gap_measures_nothing():
    s = Settings()
    m = PackModel()
    p = make(info(soc=98, cell_max=4.12, cell_min=4.10, current=0.5, soh=80))
    m.step(p, T0, s)
    m.set_full(p, T0, s)
    t = discharge(m, p, s, T0, 30)
    t = discharge(m, p, s, t + 1200, 30)  # 20 minutes without data first
    m.set_empty(p, t, s)
    assert m.capacity(p, t)[1] != "counted"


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


def test_the_daily_delta_is_the_one_at_the_highest_soc():
    s = Settings()
    m = PackModel()
    p = make(info(soc=96, cell_min=4.10, cell_max=4.106))
    t = _feed(m, p, s, T0, 11, soc=96, cell_min=4.10, cell_max=4.106)
    t = _feed(m, p, s, t, 22, soc=92, cell_min=4.05, cell_max=4.076)  # discharged: a larger delta at a lower SoC
    assert [(d["mv"], d["soc"]) for d in m.delta_daily] == [(6.0, 96)]
    t = _feed(m, p, s, t, 11, soc=96, cell_min=4.10, cell_max=4.108)  # the same SoC: the latest
    assert [d["mv"] for d in m.delta_daily] == [8.0]
    t = _feed(m, p, s, t, 11, soc=98, cell_min=4.10, cell_max=4.112)
    assert [(d["mv"], d["soc"]) for d in m.delta_daily] == [(12.0, 98)]


def test_a_stored_delta_without_a_soc_is_replaced():
    m = PackModel()
    m._store_delta(16.0, 91.0, T0)
    del m.delta_daily[0]["soc"]  # as saved by 0.12.14
    assert m._store_delta(6.0, 90.5, T0 + 60)
    assert [d["mv"] for d in m.delta_daily] == [6.0]


def test_the_delta_after_a_short_balancing_counts_for_the_need():
    s = Settings()
    m = PackModel({"last_balanced": T0 - 2 * 86400, "delta_daily": [{"date": "a", "mv": 16.0, "t": T0 - 86400}]})
    assert m.need(s, T0)[0] == "watch"
    p = make(info(soc=97, cell_min=4.10, cell_max=4.112))
    t = _feed(m, p, s, T0, 11, soc=97, cell_min=4.10, cell_max=4.112)  # 12 mV before it
    t = _feed(m, p, s, t, 35, soc=97, cell_min=4.10, cell_max=4.112, balancing="Active", bms="STANDBY")
    # 6 mV after it, at a lower SoC, and the current is over the limit in between: no 10 minutes at rest in a row
    t = _feed(m, p, s, t, 5, soc=96, cell_min=4.10, cell_max=4.106)
    t = _feed(m, p, s, t, 2, soc=96, cell_min=4.10, cell_max=4.106, current=8.0)
    _feed(m, p, s, t, 5, soc=96, cell_min=4.10, cell_max=4.106)
    assert m.last_balanced == T0 - 2 * 86400  # too short to count as a balancing
    assert [d["mv"] for d in m.delta_daily] == [16.0, 6.0]
    assert m.need(s, t)[0] == "ok"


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
    assert rec["hours"] == 4.0 and rec["rate_is_minimum"] is True
    assert PackModel().recommended_hours(20.0) is None


def test_asleep_again_soon_after_waking_gives_the_end_of_the_last_balancing():
    s = Settings()
    m = PackModel()
    p = make(info(soc=96, cell_min=4.10, cell_max=4.113))
    t = _feed(m, p, s, T0, 10, soc=96, cell_min=4.10, cell_max=4.113)  # 13 mV just before
    t = _feed(m, p, s, t, int(5.5 * 60), soc=96, cell_min=4.10, cell_max=4.113, balancing="Active", bms="STANDBY")
    t = _feed(m, p, s, t, 6, soc=96, cell_min=4.11, cell_max=4.115)  # 5 mV, awake for 6 minutes only
    assert m.balancing_log[-1]["delta_end"] is None
    _feed(m, p, s, t, 2, soc=96, cell_min=4.11, cell_max=4.115, balancing="Active", bms="STANDBY")
    e = m.balancing_log[-1]
    assert e["delta_start"] == 13.0 and e["delta_end"] == 5.0
    assert e["rate_mv_h"] == round(8 / 5.5, 2) and e["done_early"] is True

    # stored by 0.12.7 while asleep again: the end is filled in at the start
    night = {**e, "delta_end": None, "rate_mv_h": None, "done_early": None}
    m = PackModel({"balancing_log": [dict(night)], "sleep_since": night["end"] + 340, "sleep_delta_start": 5.0})
    assert m.balancing_log[-1]["delta_end"] == 5.0 and m.balancing_log[-1]["rate_mv_h"] == round(8 / 5.5, 2)
    # much later: that is no end value of it
    m = PackModel({"balancing_log": [dict(night)], "sleep_since": night["end"] + 3600, "sleep_delta_start": 5.0})
    assert m.balancing_log[-1]["delta_end"] is None


def test_a_sleep_of_4_hours_counts_and_old_entries_from_4_hours_get_a_rate():
    s = Settings()
    m = PackModel()
    p = make(info(soc=96, cell_min=4.10, cell_max=4.130))
    t = _feed(m, p, s, T0, 10, soc=96, cell_min=4.10, cell_max=4.130)  # 30 mV just before
    t = _feed(m, p, s, t, 4 * 60 + 30, soc=96, cell_min=4.10, cell_max=4.130, balancing="Active", bms="STANDBY")
    t = _feed(m, p, s, t, 11, soc=96, cell_min=4.11, cell_max=4.119)  # 9 mV after waking
    e = m.balancing_log[-1]
    assert e["hours"] == 4.5 and e["rate_mv_h"] == round(21 / 4.5, 2) and m.last_balanced == e["end"]

    # stored up to 0.12.6: 5.5 h was too short, so it had no rate and did not set the last balancing
    old = {"start": T0, "end": T0 + 5.5 * 3600, "hours": 5.5, "delta_before": None, "delta_start": 25.0,
           "delta_end": 14.0, "delta_after": None, "rate_mv_h": None, "done_early": None}
    short = {**old, "start": T0 - 86400, "end": T0 - 86400 + 3 * 3600, "hours": 3.0}
    m = PackModel({"last_balanced": T0 - 30 * 86400, "balancing_log": [short, old]})
    assert m.balancing_log[-1]["rate_mv_h"] == 2.0 and m.balancing_log[-1]["done_early"] is False
    assert m.balancing_log[0]["rate_mv_h"] is None
    assert m.last_balanced == T0 + 5.5 * 3600


def _full_charge(m, s, t, remaining, soc=99.0):
    p = make(info(soc=soc, cell_min=4.09, cell_max=4.11, current=0.5, remaining=remaining), t)
    m.step(p, t, s)
    m.set_full(p, t, s)
    return p


def test_capacity_at_full_is_the_median_of_the_last_five():
    s = Settings()
    m = PackModel()
    p = _full_charge(m, s, T0, remaining=14850)  # 15.0 kWh
    assert m.capacity(p, T0) == (15000.0, "full")
    _full_charge(m, s, T0 + 600, remaining=14751)  # the same full charge: updated, not a second reading
    assert len(m.cap_readings) == 1 and m.capacity(p, T0 + 600)[0] == 14900.0
    day = 86400
    two = PackModel(m.to_dict())
    _full_charge(two, s, T0 + day, remaining=15600 * 0.99)
    assert two.capacity(p, T0 + day)[0] == 14900.0  # of two the lowest
    for i, wh in enumerate((15100, 17160, 15000, 14800), 1):  # a stray high one does not come through
        _full_charge(m, s, T0 + i * day, remaining=wh * 0.99)
    assert abs(m.capacity(p, T0 + 4 * day)[0] - 15000) < 1
    for i in range(5, 8):  # it follows the pack down
        _full_charge(m, s, T0 + i * day, remaining=14000 * 0.99)
    assert abs(m.capacity(p, T0 + 7 * day)[0] - 14000) < 1
    assert m.full_capacity(T0 + 200 * day) is None  # too old


def test_capacity_is_not_measured_at_full_below_98():
    s = Settings()
    m = PackModel()
    p = _full_charge(m, s, T0, remaining=14700, soc=89.5)  # the SoC lags: it would give 16.4 kWh
    assert m.cap_readings == [] and m.capacity(p, T0)[1] != "full"
    _full_charge(m, s, T0 + 86400, remaining=14700, soc=97.5)
    assert m.cap_readings == []
    _full_charge(m, s, T0 + 2 * 86400, remaining=14700, soc=98.0)
    assert m.capacity(p, T0 + 2 * 86400) == (15000.0, "full")


def test_a_counted_capacity_comes_before_the_bms_at_full():
    s = Settings()
    m = PackModel()
    p = _full_charge(m, s, T0, remaining=14850)
    m._add_reading(13300.0, T0 + 60, "counted", 22040.0)
    assert m.capacity(p, T0 + 60) == (14000.0, "counted")


def _old_state(**kw):
    """As saved by 0.12.12: the measurements at full have no SoC."""
    readings = [{"t": T0 - 8 * 86400, "wh": 17160.0, "src": "full"}, {"t": T0 - 3 * 86400, "wh": 17000.0, "src": "full"},
                {"t": T0 - 86400, "wh": 14960.0, "src": "full"}]
    return {"cap_readings": readings, "bms_ratio": [15000.0] * 3, "anchor": "full",
            "energy_wh": 17160 * 0.95 - 7000, "bms_wh": 9000.0} | kw


def test_old_measurements_are_dropped_and_the_energy_moves_with_the_capacity_once():
    s = Settings()
    m = PackModel(PackModel(_old_state()).to_dict())  # saved again before the pack was heard
    assert m.cap_readings == [] and m.cap_before == 17160.0
    p = make(info(soc=52.0))
    assert m.capacity(p, T0) == (17160.0, "full")  # not before the energy is moved too
    events = m.step(p, T0, s)
    assert m.capacity(p, T0) == (15000.0, "bms") and any("measured anew" in e for e in events)
    assert abs(m.energy_wh - (15000 * 0.95 - 7000)) < 1  # what was taken out since full stays
    assert abs(m.bms_wh - 15000 * 0.47) < 1
    energy = m.energy_wh
    m2 = PackModel(m.to_dict())
    m2.step(p, T0 + 5, s)
    assert m2.cap_before is None and abs(m2.energy_wh - energy) < 1


def test_the_move_to_the_new_capacity_waits_for_a_soc_to_trust():
    s = Settings()
    m = PackModel(_old_state())
    m.step(make(info(soc=0.0, cell_min=0.0, cell_max=0.0)), T0, s)  # an emulator that just started
    assert m.cap_before == 17160.0 and m.bms_wh == 9000.0
    m.awake_since = T0
    m.step(make(info(soc=20.0)), T0 + 5, s)  # the SoC often jumps just after waking
    assert m.cap_before == 17160.0
    m.step(make(info(soc=52.0), T0 + 600), T0 + 600, s)
    assert m.cap_before is None and abs(m.bms_wh - 15000 * 0.47) < 1


def test_calibrated_energy_moves_with_the_capacity_also_on_the_controllers_scale():
    m = PackModel(_old_state(anchor="bms", energy_wh=17160 * 0.47))
    m.step(make(info(soc=52.0)), T0, Settings())
    assert abs(m.energy_wh - 15000 * 0.47) < 1
    s = Settings(controller_min_soc=-5.0)
    m = PackModel(_old_state(energy_wh=17160 * 1.05 * 0.95 - 7000))
    m.step(make(info(soc=52.0)), T0, s)
    assert abs(m.energy_wh - (15000 * 1.05 * 0.95 - 7000)) < 1


def test_dropping_old_measurements_asleep_from_the_minimum_and_with_a_counted_one():
    s = Settings()
    asleep = PackModel(_old_state(bms_wh=16000.0))
    p = make(info(soc=96.0, balancing="Active", bms="STANDBY"))
    asleep.step(p, T0, s)
    assert abs(asleep.bms_wh - 15000 * 0.91) < 1
    low = PackModel(_old_state(anchor="empty", energy_wh=3000.0))  # counted up from the minimum: not from the capacity
    low.step(make(info(soc=30.0)), T0, s)
    assert low.energy_wh == 3000.0
    state = _old_state()
    state["cap_readings"].append({"t": T0 - 3600, "wh": 14250.0, "src": "counted"})
    counted = PackModel(state)
    assert counted.cap_before is None and [r["src"] for r in counted.cap_readings] == ["counted"]


def test_a_short_restart_is_counted_across():
    s = Settings()
    m = PackModel()
    p = make(info(soc=50, power=-4000, current=-10))
    m.step(p, T0, s)
    m2 = PackModel(m.to_dict())
    e = m2.energy_wh
    p.update_info(info(soc=50, power=-4000, current=-10), T0 + 180)
    m2.step(p, T0 + 180, s)
    assert abs(e - m2.energy_wh - 200) < 0.01


def test_a_full_charge_on_the_controllers_scale_ends_at_full_and_never_above():
    """The controller scales -5..100 %: charging from its 9.52 to 100 % must add the same share of the capacity."""
    s = Settings(controller_min_soc=-5.0)
    p, m = Pack("p"), PackModel()
    m.bms_ratio = [15000.0] * 3
    p.update_info(info(soc=5.0, remaining=750.0, power=0), T0)
    m.step(p, T0, s)
    usable = m.usable_wh(p, T0, s.inverter_min_soc, s.scale_factor)
    assert abs(usable - 15000 * 1.05 * 0.95) < 0.01
    assert abs(m.energy_wh - 15000 * (0.05 + 0.05 - 0.0525)) < 1  # real 5 %, above the inverter's 5 % (real 0.25 %)
    t = T0
    steps = int(15000 * 0.95 / 62.5)  # 95 % of the real 15 kWh, 7.5 kW in steps of 30 s
    for i in range(steps + 1):
        t = T0 + 30 * (i + 1)
        p.update_info(info(soc=50.0, remaining=7500.0, power=7500), t)
        m.step(p, t, s)
    assert 0.99 * usable < m.energy_wh <= usable
    for i in range(40):
        t += 30
        p.update_info(info(soc=99.0, remaining=14850.0, power=7500), t)
        m.step(p, t, s)
    assert m.energy_wh <= m.usable_wh(p, t, s.inverter_min_soc, s.scale_factor)


def test_a_short_sleep_gets_no_rate_also_in_the_saved_history():
    short = {"start": T0, "end": T0 + 4320, "hours": 1.2, "delta_before": 16.0, "delta_start": 16.0,
             "delta_end": 11.0, "delta_after": 11.0, "rate_mv_h": 4.17, "done_early": False}
    real = {**short, "hours": 6.6, "rate_mv_h": 0.76}
    m = PackModel({"balancing_log": [short, real]})
    assert [e["rate_mv_h"] for e in m.balancing_log] == [None, 0.76]
    PackModel._rate(m.balancing_log[0])
    assert m.balancing_log[0]["rate_mv_h"] is None and m.balancing_log[0]["delta_end"] == 11.0
    assert m.recommended_hours(14.0)["sessions"] == 1


def test_bms_energy_moves_with_the_count_and_is_pulled_slowly_toward_the_bms():
    s = Settings()
    m = PackModel()
    p = make(info(soc=50, remaining=10000))
    t = _feed(m, p, s, T0, 20, soc=50, remaining=10000)  # long enough for the BMS-based capacity
    t = _feed(m, p, s, t, 120, soc=50, remaining=10000)  # and for the energy to catch up with it
    cap = m.usable_wh(p, t, s.inverter_min_soc, s.scale_factor)
    start = m.bms_wh
    assert abs(start - cap * 45 / 95) < 1
    # The BMS SoC jumps 5 points while idle: spread out at 500 Wh an hour
    t = _feed(m, p, s, t, 10, soc=55, remaining=11000)
    assert abs(m.bms_wh - start - 500 * 10 / 60) < 1
    t = _feed(m, p, s, t, 120, soc=55, remaining=11000)
    assert abs(m.bms_wh - cap * 50 / 95) < 1
    # Discharging at 3 kW with the BMS SoC not yet moved: follows the count, pulled back by at most the same rate
    before = m.bms_wh
    _feed(m, p, s, t, 10, soc=55, remaining=11000, voltage=380.0, current=-7.9, power=-3000.0)
    assert abs((before - m.bms_wh) - (3000 * 9 / 60 - 500 * 9 / 60)) < 30


def test_bms_energy_is_held_while_asleep_and_just_after_waking_and_set_at_the_stops():
    s = Settings()
    m = PackModel()
    p = make(info(soc=50))
    t = _feed(m, p, s, T0, 2, soc=50)
    held = m.bms_wh
    t = _feed(m, p, s, t, 60, soc=50, balancing="Active", bms="STANDBY")
    assert m.bms_wh == held
    t = _feed(m, p, s, t, 9, soc=58)  # awake, the SoC jumped: not followed for 10 minutes
    assert m.bms_wh == held and m.awake_since is not None
    t = _feed(m, p, s, t, 3, soc=58)
    assert m.bms_wh > held
    m.set_full(p, t, s)
    assert m.bms_wh == m.energy_wh
    m.set_empty(p, t, s)
    assert m.bms_wh == m.energy_wh == 0.0


def _bms(m, p, s, t, minutes, soc, remaining, **kw):
    """Minutes with the BMS at this SoC and remaining energy. Returns the time after and the messages."""
    said = []
    for _ in range(minutes):
        p.update_info(info(soc=soc, remaining=remaining, **kw), t)
        said += m.step(p, t, s)
        t += 60
    return t, said


def _soc_jumped_at_full(m, s):
    """28 Dec 2026: from 92.5 to 100 % at once, the remaining energy stays at 14.04 kWh, the inverter stops."""
    p = make(info(soc=92.5, remaining=14040))
    t, _ = _bms(m, p, s, T0, 30, 92.5, 14040)
    t, _ = _bms(m, p, s, t, 3, 100, 14040)
    return p, t, m.set_full(p, t, s)


def test_capacity_at_full_waits_until_the_remaining_energy_has_followed_the_soc():
    s = Settings()
    m = PackModel()
    m._add_reading(15790.0, T0 - 86400, "full", 22040.0, 99.0)
    p, t, said = _soc_jumped_at_full(m, s)
    assert any("not measured yet" in e for e in said)
    assert len(m.cap_readings) == 1 and m.capacity(p, t) == (15790.0, "full")
    t, _ = _bms(m, p, s, t, 80, 100, 14040)  # longer than the hour compared: still not taken
    assert len(m.cap_readings) == 1
    m = PackModel(m.to_dict())  # a restart while it waits
    for remaining in (14400, 14900, 15200, 15400):  # it follows: not measured on the way
        t, _ = _bms(m, p, s, t, 1, 100, remaining)
    assert len(m.cap_readings) == 1
    t, said = _bms(m, p, s, t, 8, 100, 15480)
    assert [r["wh"] for r in m.cap_readings] == [15790.0, 15480.0] and m.full_wait is None
    assert sum("capacity measured at full" in e for e in said) == 1
    assert abs(m.energy_wh - 15480 * 0.95) < 1 and abs(m.bms_wh - 15480 * 0.95) < 1  # moved with the capacity


def test_capacity_at_full_is_skipped_when_the_bms_does_not_settle():
    s = Settings()
    m = PackModel()
    p, t, _ = _soc_jumped_at_full(m, s)
    _bms(m, p, s, t, 125, 100, 14040)  # 2 hours
    assert m.cap_readings == [] and m.full_wait is None

    m = PackModel()
    p, t, _ = _soc_jumped_at_full(m, s)
    _, said = _bms(m, p, s, t, 10, 100, 14040, current=-5.0)  # discharged
    assert m.cap_readings == [] and m.full_wait is None
    assert sum("did not follow" in e for e in said) == 1

    m = PackModel()
    p, t, _ = _soc_jumped_at_full(m, s)
    _bms(m, p, s, t, 1, 100, 14040, balancing="Active", bms="STANDBY")  # sent to balance
    assert m.cap_readings == [] and m.full_wait is None


def test_capacity_at_full_is_measured_at_once_after_a_normal_charge():
    s = Settings()
    m = PackModel()
    p = make(info(soc=60, remaining=9300))
    t = T0
    for i in range(81):  # 60 to 100 % in steps of 0.5, a minute each
        t, _ = _bms(m, p, s, t, 1, 60 + i * 0.5, 9300 + i * 77.5)
    m.set_full(p, t, s)
    assert [r["wh"] for r in m.cap_readings] == [15500.0] and m.full_wait is None


def test_a_too_low_measurement_from_before_the_check_is_dropped_once():
    """Battery 2 as saved by 0.12.15."""
    s = Settings(controller_min_soc=-5.0)
    state = {"cap_readings": [{"t": T0 - 86400, "wh": 15790.0, "src": "full", "soc": 99.0},
                              {"t": T0, "wh": 14040.0, "src": "full", "soc": 100.0}],
             "bms_ratio": [15000.0] * 3, "anchor": "full", "energy_wh": 14040 * 1.05 * 0.95 - 3000, "bms_wh": 9000.0}
    m = PackModel(PackModel(state).to_dict())
    p = make(info(soc=75.0), T0 + 60)
    assert m.cap_before == 14040.0  # not before the energy is moved too
    m.step(p, T0 + 60, s)
    assert [r["wh"] for r in m.cap_readings] == [15790.0]
    assert abs(m.capacity(p, T0 + 60, factor=1.05)[0] - 15790 * 1.05) < 1
    assert abs(m.energy_wh - (15790 * 1.05 * 0.95 - 3000)) < 1
    # measured with the check, one this low stays
    m._add_reading(14040.0, T0 + 86400, "full", 22040.0, 100.0)
    again = PackModel(m.to_dict())
    assert len(again.cap_readings) == 2 and again.cap_before is None
