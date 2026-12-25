import asyncio
from datetime import datetime, timedelta

from be_interunit_control.balancing import Forecast
from be_interunit_control.engine import Engine
from be_interunit_control.store import Store

from helpers import info, raw

T0 = 1_800_000_000.0
PACKS = ["battery-emulator-31ec", "battery-emulator-add0", "battery-emulator-cfac"]
CTRL = "battery-emulator-d288"


class Sent:
    def __init__(self):
        self.items = []

    async def __call__(self, topic, payload):
        self.items.append((topic, payload))
        return True

    def commands(self):
        return [(t.split("/")[0], t.split("/")[-1], p) for t, p in self.items]


def setup(tmp_path, voltages=(385.0, 385.0, 385.0), currents=(0.0, 0.0, 0.0), t=T0):
    e = Engine(Store(tmp_path), now=t)
    sent = Sent()
    e.publisher = sent
    e.mqtt_connected = lambda: True
    feed(e, t, voltages, currents)
    return e, sent


def feed(e, t, voltages=(385.0, 385.0, 385.0), currents=(0.0, 0.0, 0.0), ctrl_power=0.0, ctrl_soc=50.0, **kw):
    e.on_mqtt(f"{CTRL}/status", b"online", t)
    e.on_mqtt(f"{CTRL}/info", raw(info(total=66120, remaining=36080, power=ctrl_power, SOC=ctrl_soc)), t)
    for topic, v, c in zip(PACKS, voltages, currents):
        e.on_mqtt(f"{topic}/status", b"online", t)
        e.on_mqtt(f"{topic}/info", raw(info(voltage=v, current=c, **kw.get(topic, {}))), t)


def run(e, t):
    asyncio.run(e.tick(t))


def drain(e, t, n=12):
    for i in range(n):
        run(e, t + i * 3.1)


def test_discovery_roles(tmp_path):
    e, _ = setup(tmp_path)
    assert e.packs[CTRL].role == "controller"
    assert all(e.packs[p].role == "pack" for p in PACKS)
    assert all(e.packs[p].controller == CTRL for p in PACKS)


def test_system_counts_only_packs_that_are_in(tmp_path):
    e, _ = setup(tmp_path)
    s = e.system(T0)
    assert s["packs_out"] == []
    assert s["capacity_online_kwh"] == s["capacity_total_kwh"]
    e.on_mqtt(f"{PACKS[1]}/status", b"offline", T0 + 1)
    s = e.system(T0 + 1)
    assert s["packs_out"] == [PACKS[1]]
    assert s["capacity_missing_kwh"] > 15


def test_a_short_drop_out_is_held_in_the_shown_figures_for_five_minutes(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    before = e.snapshot(T0)["system"]
    # An emulator update: offline for two minutes, then back
    e.on_mqtt(f"{PACKS[1]}/status", b"offline", T0 + 10)
    for p in (PACKS[0], PACKS[2]):
        e.on_mqtt(f"{p}/info", raw(info()), T0 + 120)
    shown = e.snapshot(T0 + 130)["system"]
    assert shown["stored_kwh"] == before["stored_kwh"] and shown["capacity_online_kwh"] == before["capacity_online_kwh"]
    assert shown["packs_out"] == [] and shown["packs_held"] == [PACKS[1]] and shown["capacity_missing_kwh"] == 0
    assert e.system(T0 + 130)["packs_out"] == [PACKS[1]]  # the decisions only use what is in
    feed(e, T0 + 140)
    run(e, T0 + 140)
    assert e.snapshot(T0 + 140)["system"]["packs_held"] == []
    # Out for longer: dropped once the five minutes are up
    e.on_mqtt(f"{PACKS[1]}/status", b"offline", T0 + 150)
    for p in (PACKS[0], PACKS[2]):
        e.on_mqtt(f"{p}/info", raw(info()), T0 + 420)
    assert e.snapshot(T0 + 140 + 299)["system"]["packs_held"] == [PACKS[1]]
    late = e.snapshot(T0 + 140 + 301)["system"]
    assert late["packs_out"] == [PACKS[1]] and late["packs_held"] == [] and late["capacity_missing_kwh"] > 15


def test_a_balancing_pack_stays_counted_while_the_others_hold_energy(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    full = e.snapshot(T0)["system"]
    assert e.action("start_balancing", PACKS[0], T0) is None
    asleep = {PACKS[0]: {"balancing": "Active", "bms": "STANDBY"}}
    t = T0 + 600  # long past the drop-out hold
    feed(e, t, **asleep)
    run(e, t)
    assert e.session["confirmed"]
    shown = e.snapshot(t)["system"]
    assert shown["capacity_online_kwh"] == full["capacity_online_kwh"] and shown["packs_held"] == [PACKS[0]]
    assert abs(shown["stored_kwh"] - full["stored_kwh"]) < 0.01
    assert e.system(t)["packs_out"] == [PACKS[0]]
    # The controller does not see it: its difference is against the packs that are in
    plain = e.system(t)
    assert shown["controller_diff_kwh"] == plain["controller_diff_kwh"]
    # The emulator goes offline for a moment: still counted
    e.on_mqtt(f"{PACKS[0]}/status", b"offline", t + 10)
    assert e.snapshot(t + 10)["system"]["packs_held"] == [PACKS[0]]
    e.on_mqtt(f"{PACKS[0]}/status", b"online", t + 20)
    feed(e, t + 20, **asleep)
    assert e.snapshot(t + 20)["system"]["packs_held"] == [PACKS[0]]
    # Another pack's emulator updates: both stay counted, the one updating is part of the others
    e.on_mqtt(f"{PACKS[1]}/status", b"offline", t + 30)
    shown = e.snapshot(t + 40)["system"]
    assert sorted(shown["packs_held"]) == sorted([PACKS[0], PACKS[1]]) and shown["capacity_missing_kwh"] == 0
    feed(e, t + 50, **asleep)
    # A restart keeps the held pack until it is heard
    e.save(t + 50)
    e2 = Engine(Store(tmp_path), now=t + 60)
    after = e2.snapshot(t + 61)["system"]
    assert after["packs_out"] == [] and after["capacity_online_kwh"] == after["capacity_total_kwh"]
    # The others nearly empty (2 kWh or less above the minimum): no longer counted, also once they are above again
    saved = {p: e.models[p].energy_wh for p in PACKS[1:]}
    for p in PACKS[1:]:
        e.models[p].energy_wh = 900.0
    assert e.snapshot(t + 50)["system"]["packs_held"] == [PACKS[0]]  # not at once
    assert _shown_after_a_minute(e, t + 50)["packs_out"] == [PACKS[0]]
    for p, wh in saved.items():
        e.models[p].energy_wh = wh
    assert e.snapshot(t + 112)["system"]["packs_out"] == [PACKS[0]]
    # In again and carrying current: counted, and no longer marked
    feed(e, t + 120, currents=(-1.0, -1.0, -1.0))
    run(e, t + 120)
    shown = e.snapshot(t + 120)["system"]
    assert shown["packs_out"] == [] and shown["packs_held"] == [] and not e.released


def _balanced_and_stopped(tmp_path):
    """A balancing the pilot started, past its hours: Stop balancing has gone out, the pack still sleeps."""
    e, sent = setup(tmp_path)
    run(e, T0)
    assert e.action("start_balancing", PACKS[0], T0) is None
    asleep = {PACKS[0]: {"balancing": "Active", "bms": "STANDBY"}}
    feed(e, T0 + 600, **asleep)
    run(e, T0 + 600)
    assert e.snapshot(T0 + 600)["system"]["packs_held"] == [PACKS[0]]
    end = e.session["planned_end"]
    feed(e, end + 1, **asleep)
    drain(e, end + 1)
    assert (PACKS[0], "STOPBALANCING", "1") in sent.commands()
    return e, end + 40, asleep


def _left_out(e, t):
    """Awake, but left out: the others carry current, it does not and is 15 V higher."""
    feed(e, t, voltages=(400, 385, 385), currents=(0.0, -10.0, -10.0), ctrl_power=-7700)
    run(e, t)


def test_a_balanced_pack_stays_counted_while_it_wakes_and_comes_back_in(tmp_path):
    e, t, asleep = _balanced_and_stopped(tmp_path)
    assert e.snapshot(t)["system"]["packs_held"] == [PACKS[0]]  # still asleep after Stop balancing
    for i in range(1, 6):  # awake and waiting to come back in
        _left_out(e, t + i * 60)
    t += 5 * 60
    assert e.session is None and e.status(e.packs[PACKS[0]], t) == "waiting_to_reconnect"
    assert e.snapshot(t)["system"]["packs_held"] == [PACKS[0]]
    # In again: counted as a normal pack
    feed(e, t + 60, currents=(-5.0, -5.0, -5.0))
    run(e, t + 60)
    shown = e.snapshot(t + 60)["system"]
    assert shown["packs_held"] == [] and shown["packs_out"] == []


def test_a_waiting_pack_above_the_others_is_counted_without_a_time_limit_until_they_are_empty(tmp_path):
    e, t, _ = _balanced_and_stopped(tmp_path)
    for i in range(1, 6):
        _left_out(e, t + i * 60)
    late = t + 10 * 3600
    e.on_mqtt(f"{PACKS[0]}/status", b"offline", late - 10)
    run(e, late - 10)
    for i in range(3):
        _left_out(e, late - 120 + i * 60)
    assert e.snapshot(late)["system"]["packs_held"] == [PACKS[0]]
    # The inverter stops at the others' minimum: the pack above them is out of reach
    for p in PACKS[1:]:
        e.models[p].energy_wh = 900.0
    assert e.snapshot(late)["system"]["packs_held"] == [PACKS[0]]  # above them only for a moment: it may be their sag
    _left_out(e, late + 60)
    _left_out(e, late + 601)
    for p in PACKS[1:]:
        e.models[p].energy_wh = 900.0
    assert _shown_after_a_minute(e, late + 601)["packs_out"] == [PACKS[0]]
    # Also after a restart, while it looks in until it has waited for a minute again
    e.save(late + 662)
    e2 = Engine(Store(tmp_path), now=late + 670)
    assert e2.snapshot(late + 671)["system"]["packs_out"] == [PACKS[0]]
    _left_out(e2, late + 675)
    for p in PACKS[1:]:
        e2.models[p].energy_wh = 900.0
    assert e2.snapshot(late + 675)["system"]["packs_out"] == [PACKS[0]]


def test_a_balancing_started_outside_the_pilot_is_counted_too(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    t = T0 + 600
    feed(e, t, **{PACKS[2]: {"balancing": "Active", "bms": "STANDBY"}})
    run(e, t)
    assert e.session["by"] == "external"
    shown = e.snapshot(t)["system"]
    assert shown["packs_out"] == [] and shown["packs_held"] == [PACKS[2]]


def test_packs_waiting_below_the_only_one_in_stay_waiting_and_counted(tmp_path):
    """21 Dec: pack 1 alone in after its balancing, a small load, 2 and 3 waiting 3 V below it."""
    e, _ = setup(tmp_path)
    t = T0
    # At 378.1 V the gap of pack 3 to the middle of the two others was exactly 1.5 V: it counted as in again
    for volts, amps in ((379.7, -1.2), (379.0, -1.2), (378.5, -1.4), (378.1, -1.8), (377.0, -5.7), (375.9, -1.7), (375.9, 0.0)):
        for _ in range(3):
            t += 40
            feed(e, t, voltages=(volts, 374.5, 374.8), currents=(amps, 0.0, 0.0))
            run(e, t)
        assert [e.status(e.packs[p], t) for p in PACKS] == ["online", "waiting_to_reconnect", "waiting_to_reconnect"]
        snap = e.snapshot(t)
        assert snap["rejoin"]["waiting"] == PACKS[1:]
        shown = snap["system"]
        assert shown["packs_held"] == PACKS[1:] and shown["packs_out"] == []
        assert shown["capacity_online_kwh"] == shown["capacity_total_kwh"] and shown["capacity_missing_kwh"] == 0
        assert e.system(t)["packs_out"] == PACKS[1:]
        if amps:
            assert e.voltage_gap(e.packs[PACKS[2]], t) == round(374.8 - volts, 2)
    # Nearly empty: they come in as the pack above them is discharged, so they stay counted
    e.models[PACKS[0]].energy_wh = 500.0
    assert e.snapshot(t)["system"]["packs_out"] == []
    feed(e, t + 10, voltages=(374.6, 374.5, 374.6), currents=(-1.0, -1.0, -1.0))
    run(e, t + 10)
    assert all(e.status(e.packs[p], t + 10) == "online" for p in PACKS)


def test_a_pack_that_is_in_does_not_get_stuck_as_waiting(tmp_path):
    # Alone in, then the system rests: the two waiting below it prove nothing
    e, _ = setup(tmp_path)
    for i in range(4):
        feed(e, T0 + i * 40, voltages=(390.0, 380.0, 380.0), currents=(5.0, 0.0, 0.0))
        run(e, T0 + i * 40)
    for i in range(4, 60):
        feed(e, T0 + i * 40, voltages=(390.0, 380.0, 380.0))
        run(e, T0 + i * 40)
    t = T0 + 59 * 40
    assert [e.status(e.packs[p], t) for p in PACKS] == ["online", "waiting_to_reconnect", "waiting_to_reconnect"]
    # Also after a restart at rest
    e.save(t)
    e = Engine(Store(tmp_path), now=t + 10)
    for i in range(1, 30):
        feed(e, t + i * 40, voltages=(390.0, 380.0, 380.0))
        run(e, t + i * 40)
    t += 29 * 40
    assert [e.status(e.packs[p], t) for p in PACKS] == ["online", "waiting_to_reconnect", "waiting_to_reconnect"]
    # All in, one with too little current to tell while the others charge: in again at the same voltage at rest
    e, sent = setup(tmp_path / "b")
    e.settings.auto_balancing = True
    for i in range(3):
        feed(e, T0 + i * 40, currents=(0.2, 3.0, 3.0))
        run(e, T0 + i * 40)
    assert e.status(e.packs[PACKS[0]], T0 + 80) == "waiting_to_reconnect"
    for i in range(3, 30):
        feed(e, T0 + i * 40, voltages=(385.6, 385.0, 385.0), currents=(-0.28, -0.28, -0.28), ctrl_power=-323)
        run(e, T0 + i * 40)
    assert not e.rejoin.active and not sent.items  # its voltage reads a little high: no reason to open anything
    for i in range(30, 33):
        feed(e, T0 + i * 40, voltages=(385.1, 385.0, 385.0), currents=(-0.28, -0.28, -0.28), ctrl_power=-323)
        run(e, T0 + i * 40)
    assert e.status(e.packs[PACKS[0]], T0 + 32 * 40) == "online"
    assert not e.rejoin.active and not sent.items


def test_auto_rejoin_is_not_started_by_a_sag_or_for_a_pack_below_the_others(tmp_path):
    e, sent = setup(tmp_path)
    e.settings.auto_balancing = True
    for i in range(40):
        volts = 374.0 if i == 30 else 379.0  # one large load: the pack that is in sags below the waiting ones
        amps = 0.0 if i == 35 else -5.0  # its own reading lags the controller's
        feed(e, T0 + i * 40, voltages=(volts, 375.0, 375.0), currents=(amps, 0.0, 0.0), ctrl_power=-1900)
        run(e, T0 + i * 40)
    assert not e.rejoin.active and not sent.items
    # The sag does not take them out of the figures either, with little left in the one that is in
    e.models[PACKS[0]].energy_wh = 900.0
    feed(e, T0 + 1600, voltages=(374.0, 375.0, 375.0), currents=(-15.0, 0.0, 0.0))
    run(e, T0 + 1600)
    assert e.snapshot(T0 + 1600)["system"]["packs_out"] == []


def _higher_pack_waits(e, seconds, power=-1000, start=T0, soc=None):
    """Pack 1 waits 15 V above the two that are in; soc is the forecast in kWh, a point each half hour."""
    amps = power / 385 / 2 or 0.0
    for dt in range(0, seconds + 1, 30):
        t = start + dt
        if soc:
            base = datetime.fromtimestamp(start).astimezone()
            e.forecast = Forecast([], [(base + timedelta(minutes=30 * i), v) for i, v in enumerate(soc)], 46.4)
            e.forecast_at = e.forecast_read_at = t
        feed(e, t, voltages=(400.0, 385.0, 385.0), currents=(0.0, amps, amps), ctrl_power=power)
        run(e, t)
        if e.rejoin.active:
            return dt
    return None


def _rejoin_engine(path, left_kwh):
    e, sent = setup(path)
    e.settings.auto_balancing = True
    run(e, T0)
    for p in PACKS[1:]:
        e.models[p].energy_wh = left_kwh * 500.0  # above the minimum, half in each
    return e, sent


def test_auto_rejoin_waits_for_a_steady_discharge(tmp_path):
    e, sent = _rejoin_engine(tmp_path, 9.0)
    # The sun charges, a cloud for 5 minutes, then sun again: never
    assert _higher_pack_waits(e, 1800, power=2000) is None
    assert e.snapshot(T0 + 1800)["rejoin"]["wait"] == {"why": "discharge"}
    assert _higher_pack_waits(e, 300, start=T0 + 1830) is None
    assert _higher_pack_waits(e, 60, power=2000, start=T0 + 2160) is None
    # The evening: after 15 minutes
    assert _higher_pack_waits(e, 1800, start=T0 + 2250) == 900
    # Refused, as another pack reports an error: the page says so
    e, sent = _rejoin_engine(tmp_path / "c", 9.0)
    for dt in range(0, 1200, 30):
        feed(e, T0 + dt, voltages=(400.0, 385.0, 385.0), currents=(0.0, -2.0, 0.0), ctrl_power=-800, **{PACKS[2]: {"emulator_status": "ERROR"}})
        run(e, T0 + dt)
    assert not e.rejoin.active and e.rejoin_wait["why"] == "refused" and PACKS[2] in e.rejoin_wait["text"]
    # A small load does not do it
    e, _ = _rejoin_engine(tmp_path / "b", 9.0)
    assert _higher_pack_waits(e, 3600, power=-200) is None


def test_auto_rejoin_waits_for_a_charge_only_if_the_others_last_until_it(tmp_path):
    night = [20.0, 19.4, 18.7, 18.0, 17.3, 16.7, 16.0, 18.0, 20.0, 22.0]  # 4 kWh used, a charge after 3 hours
    e, _ = _rejoin_engine(tmp_path / "a", 9.0)
    assert _higher_pack_waits(e, 1500, soc=night[1:]) is None
    wait = e.snapshot(T0 + 1500)["rejoin"]["wait"]
    assert wait["why"] == "charge" and 2.4 * 3600 <= wait["at"] - T0 <= 2.6 * 3600 + 1800
    e, _ = _rejoin_engine(tmp_path / "b", 5.0)
    assert _higher_pack_waits(e, 1500, soc=night[1:]) == 900
    # No charge for 3 hours, whatever comes later
    e, _ = _rejoin_engine(tmp_path / "c", 9.0)
    assert _higher_pack_waits(e, 1500, soc=[20.0 - i / 2 for i in range(12)] + [16.0, 18.0, 20.0]) == 900
    # Rising already
    e, _ = _rejoin_engine(tmp_path / "d", 9.0)
    assert _higher_pack_waits(e, 1500, soc=[20.0 + i for i in range(12)]) is None
    # Nearly empty: once it has waited its 10 minutes
    e, _ = _rejoin_engine(tmp_path / "e", 1.5)
    assert _higher_pack_waits(e, 1500, soc=night[1:]) == 600


def test_a_balancing_pack_heard_first_after_an_outage_is_not_taken_out(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    t = T0 + 700
    e.on_mqtt(f"{PACKS[0]}/info", raw(info(balancing="Active", bms="STANDBY")), t)
    run(e, t)
    assert e.snapshot(t)["system"]["packs_held"] == [PACKS[0]]
    feed(e, t + 2, **{PACKS[0]: {"balancing": "Active", "bms": "STANDBY"}})
    run(e, t + 2)
    shown = e.snapshot(t + 2)["system"]
    assert shown["packs_out"] == [] and shown["packs_held"] == [PACKS[0]]
    # Paused with the others empty: out of reach as well
    for dt in (10, 100, 330):  # not for a short pause
        feed(e, t + dt, **{PACKS[0]: {"pause": "PAUSED"}})
        run(e, t + dt)
        for p in PACKS[1:]:
            e.models[p].energy_wh = 900.0
        assert _shown_after_a_minute(e, t + dt)["packs_out"] == ([PACKS[0]] if dt == 330 else [])


def test_an_error_takes_a_pack_out_after_ten_minutes_and_a_pause_does_not(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    error = {PACKS[1]: {"emulator_status": "ERROR", "pause": "PAUSED"}}
    for dt in (30, 300, 599):
        feed(e, T0 + dt, **error)
        run(e, T0 + dt)
        assert e.status(e.packs[PACKS[1]], T0 + dt) == "fault"
        assert e.snapshot(T0 + dt)["system"]["packs_held"] == [PACKS[1]]
    feed(e, T0 + 601, **error)
    run(e, T0 + 601)
    assert e.snapshot(T0 + 601)["system"]["packs_out"] == [PACKS[1]]
    # The error is cleared by a restart of the emulator, 7 minutes in: no gap until the battery is read again
    e2, _ = setup(tmp_path / "b")
    run(e2, T0)
    for dt in (10, 420):
        feed(e2, T0 + dt, **error)
        run(e2, T0 + dt)
    feed(e2, T0 + 425, voltages=(385.0, None, 385.0), **{PACKS[1]: {"power": 0.0}})
    assert e2.snapshot(T0 + 425)["system"]["packs_held"] == [PACKS[1]]
    # The error is gone: counted at once. A pause alone never takes it out
    for dt in (700, 5000):
        feed(e, T0 + dt, **{PACKS[1]: {"pause": "PAUSED"}})
        run(e, T0 + dt)
        assert e.snapshot(T0 + dt)["system"]["packs_held"] == [PACKS[1]]
    # A restart in the middle of the error does not cut it short, and an emulator without its battery is not back
    e.save(T0 + 5000)
    e2 = Engine(Store(tmp_path), now=T0 + 5005)
    feed(e2, T0 + 5009, **error)
    assert e2.snapshot(T0 + 5009)["system"]["packs_held"] == [PACKS[1]]
    feed(e2, T0 + 5700, **error)
    assert e2.snapshot(T0 + 5700)["system"]["packs_out"] == [PACKS[1]]
    feed(e2, T0 + 5710, voltages=(385.0, None, 385.0), **{PACKS[1]: {"power": 0.0}})
    assert e2.snapshot(T0 + 5710)["system"]["packs_out"] == [PACKS[1]]
    # Out past the 5 minutes offline, then an error when it starts: it does not come back in between
    e.on_mqtt(f"{PACKS[1]}/status", b"offline", T0 + 5010)
    for p in (PACKS[0], PACKS[2]):
        e.on_mqtt(f"{p}/info", raw(info()), T0 + 5310)
    assert e.snapshot(T0 + 5310)["system"]["packs_out"] == [PACKS[1]]
    feed(e, T0 + 5320, **{PACKS[1]: {"bms": "FAULT"}})
    assert e.snapshot(T0 + 5320)["system"]["packs_out"] == [PACKS[1]]


def _shown_after_a_minute(e, t):
    """The shown figures once the others have been low for a minute."""
    e.snapshot(t)
    return e.snapshot(t + 61)["system"]


def test_manual_balancing_one_at_a_time_and_stopped_after_the_hours(tmp_path):
    e, sent = setup(tmp_path)
    run(e, T0)
    assert e.action("start_balancing", PACKS[0], T0) is None
    drain(e, T0)
    assert (PACKS[0], "STARTBALANCING", "1") in sent.commands()
    # the pack sleeps
    feed(e, T0 + 60, **{PACKS[0]: {"balancing": "Active", "bms": "STANDBY"}})
    run(e, T0 + 60)
    assert e.session["confirmed"]
    # a second pack is refused
    assert e.action("start_balancing", PACKS[1], T0 + 70) is not None
    # after 12 h it is stopped
    t = T0 + 12 * 3600 + 5
    feed(e, t, **{PACKS[0]: {"balancing": "Active", "bms": "STANDBY"}})
    drain(e, t)
    assert (PACKS[0], "STOPBALANCING", "1") in sent.commands()


def test_balancing_refused_when_another_pack_is_offline(tmp_path):
    e, _ = setup(tmp_path)
    e.on_mqtt(f"{PACKS[2]}/status", b"offline", T0 + 1)
    assert e.action("start_balancing", PACKS[0], T0 + 1) == "not all other packs are in"


def test_pack_that_does_not_sleep_is_stopped_again(tmp_path):
    e, sent = setup(tmp_path)
    e.action("start_balancing", PACKS[0], T0)
    drain(e, T0)
    t = T0 + 400
    feed(e, t)
    drain(e, t)
    assert e.session is None
    assert (PACKS[0], "STOPBALANCING", "1") in sent.commands()


def test_external_balancing_is_followed(tmp_path):
    e, sent = setup(tmp_path)
    feed(e, T0 + 10, **{PACKS[2]: {"balancing": "Active", "bms": "STANDBY"}})
    run(e, T0 + 10)
    assert e.session and e.session["by"] == "external"
    assert e.action("start_balancing", PACKS[0], T0 + 20) == "another balancing is running"
    assert sent.items == []


def test_waiting_pack_detected_and_auto_rejoin_only_when_auto_is_on(tmp_path):
    e, sent = setup(tmp_path)
    t = T0
    for i in range(15):  # the others carry 10 A each, pack 1 is idle and 15 V higher
        t = T0 + i * 60
        feed(e, t, voltages=(400, 385, 385), currents=(0.0, -10.0, -10.0), ctrl_power=-7700)
        run(e, t)
    assert e.status(e.packs[PACKS[0]], t) == "waiting_to_reconnect"
    assert PACKS[0] in e.system(t)["packs_out"]
    assert not e.rejoin.active  # auto is off: only shown
    e.settings.auto_balancing = True
    t += 60
    feed(e, t, voltages=(400, 385, 385), currents=(0.0, -10.0, -10.0), ctrl_power=-7700)
    run(e, t)
    assert e.rejoin.active
    feed(e, t + 5, voltages=(400, 385, 385), currents=(0.0, -10.0, -10.0), ctrl_power=-7700)
    drain(e, t + 5)
    assert (CTRL, "PAUSE", "PRESS") in sent.commands()
    assert all(topic == CTRL for topic, _, _ in sent.commands())  # the packs are never commanded
    assert e.rejoin.pack == PACKS[0]  # the highest pack becomes the main pack


def test_auto_off_never_starts_a_balancing(tmp_path):
    e, sent = setup(tmp_path)
    m = e.models[PACKS[0]]
    m.delta_daily = [{"date": "a", "mv": 20, "t": T0}, {"date": "b", "mv": 22, "t": T0}]
    now = datetime.fromtimestamp(T0).astimezone()
    start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    rates = [(start + timedelta(minutes=30 * i), 200.0) for i in range(80)]
    soc = [(start + timedelta(minutes=5 * i), 46.0) for i in range(480)]
    e.forecast = Forecast(rates, soc, 46.4)
    e.forecast_at = e.forecast_read_at = T0
    feed(e, T0, **{PACKS[0]: {"soc": 97}})
    drain(e, T0)
    assert e.plan and e.plan["window"] is not None
    assert e.plan.get("would_start")
    assert sent.items == []
    e.settings.auto_balancing = True
    drain(e, T0 + 40)
    assert (PACKS[0], "STARTBALANCING", "1") in sent.commands()


def test_a_provisional_window_is_never_started_and_the_deadline_is_kept(tmp_path):
    e, sent = setup(tmp_path)
    e.settings.auto_balancing = True
    m = e.models[PACKS[0]]
    m.delta_daily = [{"date": "a", "mv": 20, "t": T0}, {"date": "b", "mv": 22, "t": T0}]
    now = datetime.fromtimestamp(T0).astimezone()
    start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    rates = [(start + timedelta(minutes=30 * i), 200.0) for i in range(80)]
    # Predbat's forecast of the stored energy ends 6 h from now: a window starting now is estimated a day back
    soc = [(start - timedelta(hours=30) + timedelta(minutes=5 * i), 46.0) for i in range(37 * 12)]
    e.forecast = Forecast(rates, soc, 46.4)
    e.forecast_at = e.forecast_read_at = T0
    feed(e, T0, **{PACKS[0]: {"soc": 97}})
    drain(e, T0)
    assert e.plan["window"]["provisional"]
    assert sent.items == []
    assert e.plan["deadline"] == e.needed_since[PACKS[0]] + 7 * 86400
    e.save()
    assert Engine(Store(tmp_path), now=T0).needed_since == e.needed_since


def test_the_deadline_holds_while_the_need_flaps_and_a_stale_forecast_is_not_planned_on(tmp_path):
    e, _ = setup(tmp_path)
    m = e.models[PACKS[0]]
    m.delta_daily = [{"date": "a", "mv": 20, "t": T0}, {"date": "b", "mv": 22, "t": T0}]
    now = datetime.fromtimestamp(T0).astimezone()
    start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    e.forecast = Forecast([(start + timedelta(minutes=30 * i), 200.0) for i in range(80)],
                          [(start + timedelta(minutes=5 * i), 46.0) for i in range(480)], 46.4)
    e.forecast_at = e.forecast_read_at = T0
    run(e, T0)
    since = e.needed_since[PACKS[0]]
    m.delta_daily.append({"date": "c", "mv": 12, "t": T0})  # 2 of the last 3 >= 10 only: watch
    m.delta_daily.append({"date": "d", "mv": 12, "t": T0})
    run(e, T0 + 60)
    assert e.needed_since[PACKS[0]] == since  # kept while it is watch
    m.delta_daily.append({"date": "e", "mv": 3, "t": T0})
    m.delta_daily.append({"date": "f", "mv": 3, "t": T0})
    m.delta_daily.append({"date": "g", "mv": 3, "t": T0})
    run(e, T0 + 120)
    assert PACKS[0] not in e.needed_since  # ok: forgotten
    m.delta_daily += [{"date": "h", "mv": 20, "t": T0}, {"date": "i", "mv": 22, "t": T0}]
    run(e, T0 + 2400)  # the forecast was read 40 minutes ago
    assert e.plan["window"] is None and "older" in e.plan["reason"]


def test_a_watch_pack_gets_a_deadline_and_needed_takes_the_earlier_one(tmp_path):
    e, _ = setup(tmp_path)
    m = e.models[PACKS[0]]
    m.delta_daily = [{"date": "a", "mv": 12, "t": T0}, {"date": "b", "mv": 12, "t": T0}]  # watch
    run(e, T0)
    assert e.deadline(PACKS[0], "watch") == T0 + 14 * 86400
    m.delta_daily += [{"date": "c", "mv": 20, "t": T0}, {"date": "d", "mv": 22, "t": T0}]  # needed 10 days later
    run(e, T0 + 10 * 86400)
    assert e.deadline(PACKS[0], "needed") == T0 + 14 * 86400  # the watch deadline comes first
    e.save()
    assert Engine(Store(tmp_path), now=T0).watch_since == e.watch_since


def test_prices_come_from_the_service_and_fall_back_to_predbat(tmp_path):
    e, _ = setup(tmp_path)
    now = datetime.fromtimestamp(T0).astimezone().replace(minute=0, second=0, microsecond=0)
    soc_state = {"attributes": {"soc_max": 46.4, "results": {(now + timedelta(minutes=5 * i)).isoformat(): 40 for i in range(20)}}}
    predbat = {"attributes": {"results": {(now + timedelta(minutes=30 * i)).isoformat(): 180 for i in range(20)}}}
    answer = {"unit": "DKK/kWh", "forecast": [
        {"start": (now + timedelta(hours=i)).isoformat(), "end": (now + timedelta(hours=i + 1)).isoformat(), "price": 1.5}
        for i in range(30)
    ]}
    calls = []

    async def get(entity):
        return soc_state if entity == e.settings.predbat_soc_entity else predbat

    async def service(domain, name, data):
        calls.append((domain, name, data))
        return answer

    e.ha_get, e.ha_service = get, service
    asyncio.run(e._refresh_forecast(T0 + 1000))
    assert calls[0][:2] == ("open_spot_forecast", "get_forecast") and calls[0][2]["include_known"]
    assert e.forecast.price_source == "open_spot_forecast.get_forecast"
    assert e.forecast.rates[0][1] == 150.0
    assert e.forecast.rates_end == now + timedelta(hours=30)
    assert e.forecast_error is None

    answer = None
    asyncio.run(e._refresh_forecast(T0 + 2000))
    assert e.forecast.price_source == "predbat"
    assert e.forecast.rates[0][1] == 180
    assert "Predbat" in e.forecast_error


def test_the_controllers_soc_is_kept_in_the_history(tmp_path):
    e, _ = setup(tmp_path)
    rows = e.history_of(CTRL)
    assert rows and rows[-1][4] == 50.0  # its SoC, for the combined chart
    assert rows[-1][1] is None and rows[-1][2] is None  # no cell figures of its own
    feed(e, T0 + 30, ctrl_soc=60.0)
    assert len(e.history_of(CTRL)) == 1  # one row a minute
    feed(e, T0 + 61, ctrl_soc=61.0)
    assert e.history_of(CTRL)[-1][4] == 61.0


def test_state_survives_a_restart(tmp_path):
    e, _ = setup(tmp_path)
    e.set_pack(PACKS[0], "Battery 1", None, None)
    e.models[PACKS[0]].learned_wh = 15000
    e.save()
    e2 = Engine(Store(tmp_path))
    assert e2.packs[PACKS[0]].name == "Battery 1"
    assert e2.models[PACKS[0]].learned_wh == 15000


def test_restart_during_rejoin_lets_everything_in(tmp_path):
    e, sent = setup(tmp_path, voltages=(400.0, 385.0, 385.0), currents=(0.0, -10.0, -10.0))
    feed(e, T0, voltages=(400.0, 385.0, 385.0), currents=(0.0, -10.0, -10.0), ctrl_power=-3000)
    assert e.start_rejoin(PACKS[0], T0) is None
    run(e, T0 + 5)
    run(e, T0 + 9)  # PAUSE went out
    run(e, T0 + 15)  # 5 s later: STOP queued
    assert e.rejoin.phase == "opening"
    e2 = Engine(Store(tmp_path), now=T0 + 20)
    assert not e2.rejoin.active
    queued = [(c.topic, c.command) for c in e2.queue]
    assert (CTRL, "RESUME") in queued and all(c != "STOP" for _, c in queued)
    assert queued[-1] == (CTRL, "RESUME")


def test_pack_left_open_after_a_lost_resume_gets_it_again(tmp_path):
    e, sent = setup(tmp_path, currents=(-5.0, -5.0, -5.0))
    e.held[PACKS[1]] = {"at": T0, "tries": 0}  # RESUME went out, but the pack still reports PAUSED
    feed(e, T0 + 1000, currents=(-5.0, 0.0, -5.0), **{PACKS[1]: {"pause": "PAUSED"}})
    run(e, T0 + 1000)
    run(e, T0 + 1004)
    assert (PACKS[1], "RESUME", "PRESS") in sent.commands()
    feed(e, T0 + 1100, currents=(-5.0, 0.0, -5.0))  # running again: waiting for the pre-join without current is fine
    run(e, T0 + 1100)
    assert PACKS[1] not in e.held


def test_abort_all_always_resumes(tmp_path):
    e, sent = setup(tmp_path)
    assert e.action("abort_all", None, T0) is None
    drain(e, T0)
    assert (CTRL, "RESUME", "PRESS") in sent.commands()
    assert all((p, "RESUME", "PRESS") in sent.commands() for p in PACKS)


def test_stale_start_balancing_is_not_sent(tmp_path):
    e, sent = setup(tmp_path)
    e.publisher = None  # MQTT down
    assert e.action("start_balancing", PACKS[0], T0) is None
    e.publisher = sent
    run(e, T0 + 120)
    assert not any(c == "STARTBALANCING" for _, c, _ in sent.commands())
    assert e.session is None


def test_need_ignores_measurements_before_the_last_balancing(tmp_path):
    from be_interunit_control.model import PackModel
    from be_interunit_control.settings import Settings

    m = PackModel()
    m.delta_daily = [{"date": "a", "mv": 16, "t": T0}, {"date": "b", "mv": 17, "t": T0 + 86400}, {"date": "c", "mv": 4, "t": T0 + 3 * 86400}]
    m.last_balanced = T0 + 2 * 86400
    assert m.need(Settings(), T0 + 4 * 86400)[0] == "ok"


def test_one_bad_stored_setting_keeps_the_others():
    from be_interunit_control.settings import Settings

    s = Settings.from_dict({"auto_balancing": True, "predbat_soc_entity": "sensor.x", "balancing_hours": 6})
    assert s.auto_balancing is True and s.predbat_soc_entity == "sensor.x" and s.balancing_hours == 12.0


def test_naive_forecast_times_are_local():
    from be_interunit_control.balancing import parse_series

    out = parse_series({"2026-12-12T10:00:00": 1.0, "2026-12-12T10:30:00+01:00": 2.0})
    assert all(t.tzinfo is not None for t, _ in out)
    assert parse_series(["not", "a", "dict"]) == []


def test_controller_seen_first_as_a_pack_is_corrected(tmp_path):
    e = Engine(Store(tmp_path), now=T0)
    e.on_mqtt("ctrl/info", raw(info(total=0)), T0)
    assert e.packs["ctrl"].role == "pack"
    e.on_mqtt("ctrl/info_multi", b"{}", T0 + 1)
    assert e.packs["ctrl"].role == "controller"
    assert "ctrl" not in e.models


def test_watch_above_the_default_needed_survives_a_restart():
    from be_interunit_control.settings import Settings

    s = Settings.from_dict({"watch_mv": 20, "needed_mv": 30})
    assert (s.watch_mv, s.needed_mv) == (20, 30)


def test_stop_before_sleep_ends_quietly(tmp_path):
    e, sent = setup(tmp_path)
    notes = []
    e.notifier = lambda *a: notes.append(a)
    assert e.action("start_balancing", PACKS[0], T0) is None
    drain(e, T0)
    assert e.action("stop_balancing", PACKS[0], T0 + 60) is None
    run(e, T0 + 61)
    assert e.session is None and not e._pending_notes
    assert PACKS[0] in e.session_ended


def test_negative_prices_threshold():
    from be_interunit_control.balancing import Forecast, price_threshold

    base = datetime(2026, 12, 12, 0, 0).astimezone()
    f = Forecast([(base + timedelta(minutes=30 * i), -5.0) for i in range(48)], [], None)
    assert price_threshold(f, base, 0.1) == -4.5


def test_lfp_pack_profile(tmp_path):
    from be_interunit_control.model import PackModel
    from be_interunit_control.pack import Pack

    p = Pack("lfp1", profile="lfp")
    p.update_info(info(voltage=52.0, cell_min=3.30, cell_max=3.32, total=15000, balancing="Active", bms="STANDBY"), T0)
    assert p.cells_valid  # 3.3 V cells and a 52 V pack are real readings for LFP
    assert not p.sleeping  # only BMW i3 packs sleep while they balance
    assert PackModel().capacity(p)[0] == 15000 * 84 / 100  # nominal from the emulator's total_capacity, times SOH
    assert Pack("x").profile.key == "bmw_i3"


def test_type_without_the_command_cannot_be_started(tmp_path):
    e, sent = setup(tmp_path)
    assert e.set_pack(PACKS[0], None, None, None, "nmc") is None
    assert "cannot be told to balance" in e.action("start_balancing", PACKS[0], T0)
    assert e.set_pack(PACKS[0], None, None, None, "lead") is not None
    e.save()
    e2 = Engine(Store(tmp_path), now=T0)
    assert e2.packs[PACKS[0]].profile_key == "nmc"
    assert {p["key"] for p in e2.snapshot(T0)["profiles"]} == {"bmw_i3", "nmc", "lfp"}


def test_inverter_stopped_at_its_minimum_sets_every_pack_in_to_zero(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    assert all(e.models[p].energy_wh > 0 for p in PACKS)
    feed(e, T0 + 10, ctrl_soc=5.0, ctrl_power=-2000)
    run(e, T0 + 10)
    feed(e, T0 + 200, ctrl_soc=5.0, ctrl_power=-2000)  # still discharging: not yet
    run(e, T0 + 200)
    assert all(e.models[p].energy_wh > 0 for p in PACKS)
    feed(e, T0 + 210, ctrl_soc=5.0, ctrl_power=0)
    run(e, T0 + 210)
    stored_before = e.system(T0 + 210)["stored_kwh"]
    feed(e, T0 + 340, ctrl_soc=5.0, ctrl_power=0)
    run(e, T0 + 340)
    assert all(e.models[p].energy_wh == 0 and e.models[p].anchor == "empty" for p in PACKS)
    sysfig = e.system(T0 + 340)
    # The log says what the count showed just before the stop, per pack and for all of them
    per_pack = [ev for ev in e.events if ev["message"].startswith("at the inverter's minimum: the energy was")]
    assert {ev["pack"] for ev in per_pack} == {e.packs[p].name for p in PACKS}
    stop = [ev["message"] for ev in e.events if ev["message"].startswith("the inverter stopped at its minimum")]
    assert stop == [f"the inverter stopped at its minimum SoC (5 %): the stored energy of the packs in was "
                    f"{stored_before:.2f} kWh, now {sysfig['stored_kwh']:.2f} kWh "
                    f"({stored_before - sysfig['stored_kwh']:+.2f} kWh)"]
    # Predbat's scale: at the inverter's minimum the stored energy is its reserve, 5 % of the capacity
    assert sysfig["stored_kwh"] == sysfig["reserve_kwh"] > 0
    assert abs(sysfig["reserve_kwh"] - sysfig["capacity_online_kwh"] * 0.05) < 0.02
    assert sysfig["stored_usable_kwh"] == 0 and sysfig["stored_soc"] == 5.0
    assert e.stop_done["empty"]


def test_a_stop_at_a_minimum_the_inverter_raised_a_little_counts_with_the_soc_it_stopped_at(tmp_path):
    # As on 23 Dec: discharging at 6.19 %, the inverter stops at its own 6 % with the controller on 5.71 %, and the
    # SoC springs back to 6.19 % once the load is off
    e, _ = setup(tmp_path)
    run(e, T0)
    feed(e, T0 + 10, ctrl_soc=6.19, ctrl_power=-2850)
    run(e, T0 + 10)
    feed(e, T0 + 20, ctrl_soc=5.71, ctrl_power=67)
    run(e, T0 + 20)
    for t in (T0 + 45, T0 + 100, T0 + 150):
        feed(e, t, ctrl_soc=6.19, ctrl_power=33)
        run(e, t)
    assert e.stop_done["empty"]
    for p in PACKS:
        m = e.models[p]
        usable = m.usable_wh(e.packs[p], T0 + 150, 5.0, e.settings.scale_factor)
        assert m.anchor == "empty" and abs(m.energy_wh - usable * 0.71 / 95) < 1
        assert abs(m.swing["net_wh"] - m.energy_wh) < 1e-6  # counts toward the capacity at the next full
    stop = [ev["message"] for ev in e.events if ev["message"].startswith("the inverter stopped at its minimum")]
    assert len(stop) == 1 and "raised: stopped at 5.7 %" in stop[0]


def test_no_stop_at_the_minimum_after_a_charge_or_further_above_it(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    # A charge that ends at 6 %: not the inverter's minimum
    feed(e, T0 + 10, ctrl_soc=6.0, ctrl_power=2000)
    run(e, T0 + 10)
    for t in (T0 + 20, T0 + 100, T0 + 200):
        feed(e, t, ctrl_soc=6.0, ctrl_power=0)
        run(e, t)
    assert not e.stop_done.get("empty")
    # A discharge that stops at 8 %: a minimum raised further, to hold the battery
    feed(e, T0 + 210, ctrl_soc=8.0, ctrl_power=-2000)
    run(e, T0 + 210)
    for t in (T0 + 220, T0 + 300, T0 + 400):
        feed(e, t, ctrl_soc=8.0, ctrl_power=0)
        run(e, t)
    assert not e.stop_done.get("empty")
    assert all(e.models[p].anchor != "empty" for p in PACKS)


def test_inverter_stopped_at_its_maximum_sets_every_pack_in_to_full(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    feed(e, T0 + 10, ctrl_soc=100.0, ctrl_power=0)
    run(e, T0 + 10)
    feed(e, T0 + 140, ctrl_soc=100.0, ctrl_power=0)
    run(e, T0 + 140)
    for p in PACKS:
        m = e.models[p]
        assert m.anchor == "full" and abs(m.energy_wh - m.usable_wh(e.packs[p], T0 + 140)) < 0.01
    sysfig = e.system(T0 + 140)
    assert abs(sysfig["stored_kwh"] - sysfig["capacity_online_kwh"]) < 0.05 and sysfig["stored_soc"] == 100.0
    # Taken once: the next stop at the maximum counts after the SoC has been down 2 %
    e.models[PACKS[0]].energy_wh -= 1000
    feed(e, T0 + 400, ctrl_soc=100.0, ctrl_power=0)
    run(e, T0 + 400)
    assert e.models[PACKS[0]].energy_wh < e.models[PACKS[0]].usable_wh(e.packs[PACKS[0]], T0 + 400) - 900


def _stop_at_full(e, t, **packs):
    """Two minutes idle at the inverter's maximum."""
    for at in (t, t + 130):
        feed(e, at, ctrl_soc=100.0, ctrl_power=0, **packs)
        run(e, at)
    return t + 130


def _bms_figures(e, t):
    s = e.snapshot(t)["system"]
    return s["stored_bms_kwh"], s["capacity_online_kwh"]


def _asleep(soc):
    return {"soc": soc, "balancing": "Active", "bms": "STANDBY"}


def _with_a_pack_asleep(tmp_path, soc):
    e, _ = setup(tmp_path)
    feed(e, T0, **{PACKS[1]: {"soc": soc}})
    run(e, T0)
    feed(e, T0 + 10, ctrl_soc=95.0, ctrl_power=3000, **{PACKS[1]: _asleep(soc)})
    run(e, T0 + 10)
    return e


def test_at_the_inverters_maximum_the_bms_energy_is_the_capacity_until_a_discharge(tmp_path):
    e = _with_a_pack_asleep(tmp_path, 96.5)
    counted = e.models[PACKS[1]].energy_wh
    packs = {PACKS[0]: {"soc": 99.5}, PACKS[1]: _asleep(96.5), PACKS[2]: {"soc": 100.0}}
    t = _stop_at_full(e, T0 + 20, **packs)
    stored, capacity = _bms_figures(e, t)
    assert stored == capacity
    assert e.models[PACKS[1]].energy_wh == counted  # the counted energy of the balancing pack is left alone
    # An hour at full: the BMS at 99.5 % does not pull it down, nor does a load below 150 W
    for _ in range(60):
        t += 60
        feed(e, t, ctrl_soc=100.0, ctrl_power=-140, **packs)
        run(e, t)
        assert _bms_figures(e, t) == (stored, capacity)
    # One short load does not end it
    feed(e, t + 5, ctrl_soc=100.0, ctrl_power=-3000, **packs)
    run(e, t + 5)
    t = _stop_at_full(e, t + 10, **packs)
    assert _bms_figures(e, t) == (stored, capacity)
    # 100 Wh does, without a jump: the awake pack goes toward its BMS, the sleeping one stays
    for _ in range(41):
        t += 60
        feed(e, t, ctrl_soc=100.0, ctrl_power=-150, **packs)
        run(e, t)
        if e.full_hold is None:
            break
    assert e.full_hold is None and capacity - _bms_figures(e, t)[0] < 0.4
    asleep = e.models[PACKS[1]].bms_wh
    for _ in range(30):
        t += 60
        feed(e, t, ctrl_soc=99.8, ctrl_power=-150, **packs)
        run(e, t)
    m = e.models[PACKS[0]]
    assert m.bms_wh < m.usable_wh(e.packs[PACKS[0]], t) - 50
    assert e.models[PACKS[1]].bms_wh == asleep
    # Awake for 10 minutes: pulled toward its BMS as well, at most 0.5 kWh an hour
    packs[PACKS[1]] = {"soc": 96.5}
    for _ in range(21):
        t += 60
        feed(e, t, ctrl_soc=99.8, ctrl_power=-150, **packs)
        run(e, t)
    assert 50 < asleep - e.models[PACKS[1]].bms_wh < 100


def test_a_pack_that_fell_asleep_below_95_is_not_counted_as_full(tmp_path):
    for soc, full in ((94.5, False), (95.0, True)):
        e = _with_a_pack_asleep(tmp_path / str(soc), soc)
        before = e.models[PACKS[1]].bms_wh
        t = _stop_at_full(e, T0 + 20, **{PACKS[1]: _asleep(soc)})
        m = e.models[PACKS[1]]
        stored, capacity = _bms_figures(e, t)
        assert (stored == capacity) is full
        assert m.bms_wh == (m.usable_wh(e.packs[PACKS[1]], t) if full else before)


def test_full_again_after_a_small_discharge_or_a_restart_is_held_too(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    packs = {p: {"soc": 99.0} for p in PACKS}
    t = _stop_at_full(e, T0 + 10, **packs)
    for _ in range(4):
        t += 60
        feed(e, t, ctrl_soc=99.6, ctrl_power=-3000, currents=(-2.6, -2.6, -2.6), **packs)
        run(e, t)
    # Idle after a discharge is no stop at full
    t = _stop_at_full(e, t + 120, **packs)
    assert e.full_hold is None and _bms_figures(e, t)[0] < _bms_figures(e, t)[1]
    feed(e, t + 60, ctrl_soc=99.8, ctrl_power=2000, **packs)
    run(e, t + 60)
    t = _stop_at_full(e, t + 120, **packs)
    assert _bms_figures(e, t)[0] == _bms_figures(e, t)[1]
    e.models[PACKS[0]].bms_wh -= 300
    e.save(t)
    e2 = Engine(Store(tmp_path), now=t + 10)
    t = _stop_at_full(e2, t + 20, **packs)
    assert _bms_figures(e2, t)[0] == _bms_figures(e2, t)[1]


def _discharged_a_little(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    packs = {p: {"soc": 99.0} for p in PACKS}
    t = _stop_at_full(e, T0 + 10, **packs)
    for _ in range(4):
        t += 60
        feed(e, t, ctrl_soc=99.6, ctrl_power=-3000, currents=(-2.6, -2.6, -2.6), **packs)
        run(e, t)
    assert e.full_hold is None
    return e, t, packs


def test_a_restart_after_a_small_discharge_does_not_go_back_to_full(tmp_path):
    e, t, packs = _discharged_a_little(tmp_path)
    e.save(t)
    e2 = Engine(Store(tmp_path), now=t + 10)
    t = _stop_at_full(e2, t + 20, **packs)
    assert e2.full_hold is None and _bms_figures(e2, t)[0] < _bms_figures(e2, t)[1]


def test_a_discharge_while_the_controller_was_away_ends_the_hold(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    packs = {p: {"soc": 99.0} for p in PACKS}
    t = _stop_at_full(e, T0 + 10, **packs)
    e.on_mqtt(f"{CTRL}/status", b"offline", t + 5)
    run(e, t + 5)
    for p in PACKS:
        e.models[p].bms_wh -= 250
    t += 1200
    feed(e, t, ctrl_soc=98.5, ctrl_power=0, **packs)
    run(e, t)
    assert e.full_hold is None and _bms_figures(e, t)[1] - _bms_figures(e, t)[0] > 0.5


def test_a_low_pack_that_just_woke_is_not_full_but_is_once_charged_with_the_others(tmp_path):
    e, _ = setup(tmp_path)
    low = {PACKS[1]: _asleep(85.0)}
    feed(e, T0, **{PACKS[1]: {"soc": 85.0}})
    run(e, T0)
    feed(e, T0 + 5, currents=(8.0, 0.0, 8.0), ctrl_soc=99.0, ctrl_power=6000, **low)
    run(e, T0 + 5)
    feed(e, T0 + 10, ctrl_soc=100.0, **low)
    run(e, T0 + 10)
    # Awake just before the two minutes are up: it still looks in
    awake = {PACKS[1]: {"soc": 85.0}}
    for at in (T0 + 125, T0 + 135):
        feed(e, at, voltages=(392.0, 385.0, 392.0), ctrl_soc=100.0, **awake)
        run(e, at)
    assert e.status(e.packs[PACKS[1]], T0 + 135) == "online"
    assert e.full_hold == [PACKS[0], PACKS[2]]
    m = e.models[PACKS[1]]
    assert m.bms_wh < 0.9 * m.usable_wh(e.packs[PACKS[1]], T0 + 135)
    # In and charged with the others to a new stop, the SoC never far from the maximum
    packs = {PACKS[1]: {"soc": 99.0}}
    for t in range(int(T0) + 165, int(T0) + 300, 30):
        feed(e, t, ctrl_soc=99.0, **packs)
        run(e, t)
    assert e.full_hold == [PACKS[0], PACKS[2]]
    t += 30
    feed(e, t, currents=(3.0, 3.0, 3.0), ctrl_soc=99.0, ctrl_power=3000, **packs)
    run(e, t)
    t = _stop_at_full(e, t + 10, **packs)
    assert PACKS[1] in e.full_hold and _bms_figures(e, t)[0] == _bms_figures(e, t)[1]


def test_an_update_at_full_moves_to_the_new_capacity_and_stays_at_100(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    packs = {p: {"soc": 99.0, "remaining": 14850.0} for p in PACKS}
    t = _stop_at_full(e, T0 + 10, **packs)
    e.save(t)
    state = e.store.load("state")
    for m in state["models"].values():  # as 0.12.12 left it
        m["cap_readings"] = [{"t": T0 - d * 86400, "wh": 17160.0, "src": "full"} for d in (9, 3)]
        m["bms_ratio"] = [15000.0] * 3
        m["energy_wh"] = m["bms_wh"] = 17160 * 0.95
    e.store.save("state", state)
    e2 = Engine(Store(tmp_path), now=t + 10)
    assert _bms_figures(e2, t + 11) == (51.48, 51.48)  # not heard yet: capacity and energy still belong together
    feed(e2, t + 15, ctrl_soc=100.0, **packs)
    run(e2, t + 15)
    s = e2.snapshot(t + 15)["system"]
    assert s["capacity_online_kwh"] == s["stored_bms_kwh"] == s["stored_kwh"] == 45.0


def test_stored_energy_is_never_above_the_capacity(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    pack, m = e.packs[PACKS[0]], e.models[PACKS[0]]
    m.energy_wh = m.bms_wh = 30000.0
    assert e.energy_kwh(pack) == e.bms_smooth_kwh(pack) == e.capacity_kwh(pack)[0]


def test_the_figures_stay_equal_between_the_ticks(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    packs = {p: {"soc": 98.0} for p in PACKS}
    t = _stop_at_full(e, T0 + 10, **packs)
    held = [e.models[p].bms_wh for p in PACKS]
    for at in (t + 5, t + 10, t + 15):
        feed(e, at, ctrl_soc=100.0, **packs)
    assert [e.models[p].bms_wh for p in PACKS] == held


def test_a_held_pack_that_wakes_far_lower_is_let_go(tmp_path):
    e = _with_a_pack_asleep(tmp_path, 96.0)
    volts = (392.0, 385.0, 392.0)
    feed(e, T0 + 15, volts, currents=(8.0, 0.0, 8.0), ctrl_soc=99.0, ctrl_power=6000, **{PACKS[1]: _asleep(96.0)})
    run(e, T0 + 15)
    t = _stop_at_full(e, T0 + 20, **{PACKS[1]: _asleep(96.0)})
    assert PACKS[1] in e.full_hold
    awake = {PACKS[1]: {"soc": 88.0}}
    for i in range(1, 31):
        feed(e, t + i * 30, volts, ctrl_soc=100.0, **awake)
        run(e, t + i * 30)
        if i == 15:
            assert PACKS[1] in e.full_hold  # the SoC often jumps just after waking
    m = e.models[PACKS[1]]
    assert e.full_hold == [PACKS[0], PACKS[2]] and m.bms_wh < m.usable_wh(e.packs[PACKS[1]], t + 900)


def test_a_pack_offline_at_the_stop_is_held_once_it_is_back(tmp_path):
    e = _with_a_pack_asleep(tmp_path, 96.0)
    packs = {PACKS[1]: _asleep(96.0)}
    feed(e, T0 + 20, ctrl_soc=100.0, **packs)
    run(e, T0 + 20)
    feed(e, T0 + 150, ctrl_soc=100.0, **packs)
    e.on_mqtt(f"{PACKS[1]}/status", b"offline", T0 + 150)
    run(e, T0 + 150)
    assert PACKS[1] not in e.full_hold
    feed(e, T0 + 170, ctrl_soc=100.0, **packs)
    run(e, T0 + 170)
    stored, capacity = _bms_figures(e, T0 + 170)
    assert PACKS[1] in e.full_hold and stored == capacity


def test_a_moment_of_charging_after_a_discharge_is_no_new_stop_at_full(tmp_path):
    e, t, packs = _discharged_a_little(tmp_path)
    feed(e, t + 5, ctrl_soc=99.6, ctrl_power=200, **packs)
    run(e, t + 5)
    _stop_at_full(e, t + 10, **packs)
    assert e.full_hold is None


def test_a_damaged_hold_in_the_state_does_not_stop_the_start(tmp_path):
    e, _ = setup(tmp_path)
    e.full_hold, e.full_open = "x", "y"
    e.save(T0)
    state = e.store.load("state")
    state["full_out_wh"] = "x"
    e.store.save("state", state)
    e2 = Engine(Store(tmp_path), now=T0 + 10)
    assert e2.full_hold is None and e2.full_out_wh == 0.0


def test_a_pack_near_full_that_waits_to_come_in_counts_as_full(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    packs = {PACKS[1]: {"soc": 96.5}}
    volts = (392.0, 389.0, 392.0)
    for at in (T0 + 10, T0 + 80):
        feed(e, at, volts, currents=(8.0, 0.0, 8.0), ctrl_soc=99.0, ctrl_power=6000, **packs)
        run(e, at)
    assert e.status(e.packs[PACKS[1]], T0 + 80) == "waiting_to_reconnect"
    for at in (T0 + 90, T0 + 220):
        feed(e, at, volts, ctrl_soc=100.0, **packs)
        run(e, at)
    assert _bms_figures(e, T0 + 220)[0] == _bms_figures(e, T0 + 220)[1]


def test_stored_energy_is_checked_against_the_bms(tmp_path):
    e, _ = setup(tmp_path)
    for p in PACKS:
        e.on_mqtt(f"{p}/info", raw(info(SOC=60.0)), T0)
    run(e, T0)
    sysfig = e.system(T0)
    expected = sum(e.capacity_kwh(e.packs[p])[0] * 0.6 for p in PACKS)
    assert abs(sysfig["bms_kwh"] - expected) < 0.05
    assert abs(sysfig["bms_diff_kwh"] - (sysfig["stored_kwh"] - sysfig["bms_kwh"])) < 0.05
    snap = e.snapshot(T0)
    assert all(p["bms_energy_kwh"] is not None and p["bms_diff_kwh"] is not None for p in snap["packs"])


def test_the_page_compares_the_energy_above_the_minimum_with_the_remaining_the_batteries_report(tmp_path):
    left = dict(zip(PACKS, (5556.0, 7375.0, 7055.0)))
    for low, below in ((-5.0, 0.0025), (0.0, 0.05)):  # the inverter's 5 % is a real 0.25 % with the scaling, else 5 %
        e, _ = setup(tmp_path / str(low))
        e.settings.controller_min_soc = low
        for p in PACKS:
            e.models[p].bms_ratio = [15000.0] * 3
            e.models[p].bms_wh, e.models[p].energy_wh = 7000.0, 7500.0
            e.on_mqtt(f"{p}/info", raw(info(remaining=left[p])), T0)
            e.models[p].bms_wh = 7000.0
        e.on_mqtt(f"{CTRL}/info", raw(info(total=66120, remaining=19986, power=0, SOC=41.0)), T0)
        snap = e.snapshot(T0)
        s = snap["system"]
        assert s["stored_bms_usable_kwh"] == 21.0 and s["stored_usable_kwh"] == 22.5
        assert abs(s["controller_usable_kwh"] - (19.986 - 45 * below)) < 0.011
        assert abs(s["stored_bms_controller_diff_kwh"] - (21.0 - s["controller_usable_kwh"])) < 0.011
        assert abs(s["stored_bms_kwh"] - s["reserve_kwh"] - 21.0) < 0.011  # what Predbat gets, less its reserve
        for d in snap["packs"]:
            assert d["stored_usable_kwh"] == 7.0 and d["energy_usable_kwh"] == 7.5
            assert abs(d["remaining_usable_kwh"] - (left[d["topic"]] / 1000 - 15 * below)) < 0.011
            assert abs(d["remaining_diff_kwh"] - (7.0 - d["remaining_usable_kwh"])) < 0.011
        assert abs(sum(d["remaining_usable_kwh"] for d in snap["packs"]) - s["controller_usable_kwh"]) < 0.03


def test_the_controller_is_only_compared_with_the_packs_that_are_in(tmp_path):
    e = _with_a_pack_asleep(tmp_path, 96.5)
    s = e.snapshot(T0 + 10)["system"]
    usable = [e.models[p].bms_wh / 1000 for p in PACKS]
    assert s["packs_held"] == [PACKS[1]] and abs(s["stored_bms_usable_kwh"] - sum(usable)) < 0.02
    assert abs(s["stored_bms_controller_diff_kwh"] + s["controller_usable_kwh"] - usable[0] - usable[2]) < 0.02
    caps = [e.capacity_kwh(e.packs[p])[0] for p in PACKS]
    left = e.packs[CTRL].remaining_wh / 1000 - 0.05 * (caps[0] + caps[2])  # the reserve of the two that are in
    assert abs(s["controller_usable_kwh"] - left) < 0.02


def test_the_controller_is_not_compared_without_a_pack_in_or_while_one_is_paused(tmp_path):
    for i, out in enumerate((PACKS, PACKS[:1])):
        e, _ = setup(tmp_path / str(i))
        feed(e, T0)
        run(e, T0)
        assert e.snapshot(T0)["system"]["controller_usable_kwh"] is not None
        feed(e, T0 + 10, **{p: {"pause": "PAUSED"} for p in out})
        run(e, T0 + 10)
        s = e.snapshot(T0 + 10)["system"]
        assert s["stored_bms_usable_kwh"] > 0 and s["controller_kwh"] is not None
        assert s["controller_usable_kwh"] is None and s["stored_bms_controller_diff_kwh"] is None
    e = _with_a_pack_asleep(tmp_path / "asleep", 96.5)
    feed(e, T0 + 20, **{p: _asleep(96.5) for p in PACKS})
    s = e.snapshot(T0 + 20)["system"]
    assert s["stored_bms_usable_kwh"] > 0 and s["controller_usable_kwh"] is None


def test_an_empty_bms_figure_is_not_taken_as_missing(tmp_path):
    e, _ = setup(tmp_path)
    e.settings.inverter_min_soc = 0.0
    feed(e, T0)
    for p in PACKS:
        e.models[p].bms_wh, e.models[p].energy_wh = 0.0, 1500.0
    s = e.snapshot(T0)["system"]
    assert s["stored_bms_usable_kwh"] == 0.0 and s["stored_bms_controller_diff_kwh"] == -s["controller_usable_kwh"]


def test_a_pack_held_at_start_is_compared_with_the_controller(tmp_path):
    e, _ = setup(tmp_path)
    feed(e, T0)
    run(e, T0)
    before = e.snapshot(T0)["system"]
    e.on_bus_at_stop = set(PACKS)
    e._held_at_start = lambda pack, now: pack.topic == PACKS[1]
    e.packs[PACKS[1]].lwt = "offline"
    e.packs[PACKS[1]].last_seen = 0.0
    assert e.status(e.packs[PACKS[1]], T0) == "offline"
    s = e.snapshot(T0)["system"]
    for key in ("controller_usable_kwh", "stored_bms_controller_diff_kwh"):
        assert s[key] is not None and abs(s[key] - before[key]) < 0.02


def test_a_raised_minimum_to_hold_the_battery_is_no_stop(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    before = {p: e.models[p].energy_wh for p in PACKS}
    for t in (T0 + 10, T0 + 200):  # held at 42 %: idle at the SoC the hold was set to
        feed(e, t, ctrl_soc=42.0, ctrl_power=0)
        run(e, t)
    assert all(e.models[p].anchor == "soc" and abs(e.models[p].energy_wh - before[p]) < 1 for p in PACKS)


def test_inverter_power_read_from_home_assistant(tmp_path):
    e, _ = setup(tmp_path)
    e.settings.inverter_power_entity = "sensor.battery_power"

    async def ha_get(entity):
        return {"sensor.battery_power": {"state": "5124"}}.get(entity)

    e.ha_get = ha_get
    run(e, T0)
    assert e.system(T0)["inverter_power_w"] == -5124.0  # Kostal: positive is discharging


def test_every_cell_voltage_is_kept_from_spec_data(tmp_path):
    e, _ = setup(tmp_path)
    volts = [4.01 + (i % 12) * 0.001 for i in range(96)]
    volts[5] = 0.0  # not read by the BMS: no value
    volts[7] = None
    e.on_mqtt(f"{PACKS[0]}/spec_data", raw({"cell_voltages": volts, "cell_balancing": [i == 3 for i in range(96)]}), T0)
    cells = e.snapshot(T0)["packs"][0]["cells"]
    assert len(cells["v"]) == 96 and cells["v"][5] is None and cells["v"][7] is None and cells["v"][0] == 4.01
    assert cells["balancing"][3] and not cells["balancing"][4]
    assert cells["per_module"] == 12 and cells["at"] == T0
    e.on_mqtt(f"{CTRL}/spec_data", raw({"cell_voltages": volts}), T0)  # the controller has no cells of its own here
    assert e.packs[CTRL].cells == []
    # Asleep (balancing): the values are frozen, the last real ones are kept
    e.on_mqtt(f"{PACKS[0]}/info", raw(info(balancing="Active")), T0 + 60)
    e.on_mqtt(f"{PACKS[0]}/spec_data", raw({"cell_voltages": [3.7] * 96}), T0 + 60)
    assert e.packs[PACKS[0]].cells[0] == 4.01 and e.packs[PACKS[0]].cells_at == T0


def taper_setup(tmp_path, rate="11900"):
    e, _ = setup(tmp_path)
    e.settings.taper_enabled = True
    writes = []
    states = {"number.plenticore_l_g3_set_charge_rate": {"state": rate}}

    async def ha_get(entity):
        return states.get(entity)

    async def ha_call(domain, service, data):
        writes.append((domain, service, data["entity_id"], data["value"]))
        states[data["entity_id"]] = {"state": str(data["value"])}
        return True

    e.ha_get, e.ha_call = ha_get, ha_call
    return e, writes


def charge(e, t, lead_cell=4.096, lead_soc=97.0, power=6000.0, ctrl_soc=96.0):
    feed(e, t, currents=(10.0, 10.0, 10.0), ctrl_power=power, ctrl_soc=ctrl_soc,
         **{PACKS[0]: {"soc": lead_soc, "cell_max": lead_cell, "cell_min": lead_cell - 0.010},
            PACKS[1]: {"soc": 92.0, "cell_max": 4.07, "cell_min": 4.06},
            PACKS[2]: {"soc": 93.0, "cell_max": 4.07, "cell_min": 4.06}})


def test_charge_taper_lowers_gently_only_at_the_limit_and_gives_the_rate_back_at_100(tmp_path):
    e, writes = taper_setup(tmp_path)
    charge(e, T0, lead_cell=4.090)  # not yet at 4.095
    run(e, T0)
    assert writes == []
    charge(e, T0 + 10, power=3050)
    run(e, T0 + 10)
    assert writes[-1][3] == 2900 and e.taper["restore"] == 11900  # 100 W below what flows
    charge(e, T0 + 30, power=2900)
    run(e, T0 + 30)
    assert len(writes) == 1  # one step a minute
    charge(e, T0 + 80, power=2900)
    run(e, T0 + 80)
    assert writes[-1][3] == 2800
    charge(e, T0 + 150, lead_cell=4.093, power=2800)  # below the limit: held, not lowered
    run(e, T0 + 150)
    assert writes[-1][3] == 2800 and len(writes) == 2
    charge(e, T0 + 220, power=2800)  # at the limit again: on down
    run(e, T0 + 220)
    assert writes[-1][3] == 2700
    for i in range(20):
        charge(e, T0 + 300 + i * 70, power=1500)
        run(e, T0 + 300 + i * 70)
    assert writes[-1][3] == 1200  # never below 400 W per pack
    charge(e, T0 + 2000, power=200, ctrl_soc=100.0)
    run(e, T0 + 2000)
    assert writes[-1][3] == 11900 and e.taper == {}


def test_charge_taper_goes_on_when_the_others_catch_up(tmp_path):
    e, writes = taper_setup(tmp_path)
    charge(e, T0, power=3050)
    run(e, T0)
    assert writes[-1][3] == 2900
    charge(e, T0 + 70, lead_soc=94.0, power=2900)  # only 2 points ahead now, its cell still at the limit
    run(e, T0 + 70)
    assert writes[-1][3] == 2800
    charge(e, T0 + 140, lead_soc=94.0, lead_cell=4.090, power=2800)  # all cells below: held
    run(e, T0 + 140)
    assert len(writes) == 2
    feed(e, T0 + 210, currents=(10.0, 10.0, 10.0), ctrl_power=2800, ctrl_soc=97.0,
         **{PACKS[0]: {"soc": 94.0, "cell_max": 4.09, "cell_min": 4.08},
            PACKS[1]: {"soc": 93.0, "cell_max": 4.096, "cell_min": 4.08},  # another pack's cell is at the limit
            PACKS[2]: {"soc": 93.0, "cell_max": 4.07, "cell_min": 4.06}})
    run(e, T0 + 210)
    assert writes[-1][3] == 2700 and e.taper["restore"] == 11900 and e.taper["leader"] == PACKS[1]


def test_charge_taper_needs_a_pack_ahead_and_ends_on_discharge(tmp_path):
    e, writes = taper_setup(tmp_path)
    charge(e, T0, lead_soc=94.0)  # only 1 point ahead of the lowest
    run(e, T0)
    assert writes == []
    charge(e, T0 + 10)
    run(e, T0 + 10)
    assert e.taper
    charge(e, T0 + 20, power=-2000)
    run(e, T0 + 20)
    charge(e, T0 + 150, power=-2000)
    run(e, T0 + 150)
    assert writes[-1][3] == 11900 and e.taper == {}


def test_charge_taper_gives_the_rate_back_after_a_restart_or_when_switched_off(tmp_path):
    e, writes = taper_setup(tmp_path)
    charge(e, T0)
    run(e, T0)
    assert e.taper
    e.save()
    e2 = Engine(Store(tmp_path), now=T0 + 30)
    e2.ha_get, e2.ha_call = e.ha_get, e.ha_call
    e2.publisher, e2.mqtt_connected = e.publisher, e.mqtt_connected
    charge(e2, T0 + 30)
    run(e2, T0 + 30)
    assert writes[-1][3] == 11900 and e2.taper == {}
    charge(e2, T0 + 100)
    run(e2, T0 + 100)
    assert e2.taper  # on again: still ahead
    e2.settings.taper_enabled = False
    run(e2, T0 + 200)
    assert writes[-1][3] == 11900 and e2.taper == {}


def test_balance_at_the_next_charge_works_with_auto_off_and_uses_the_controllers_soc(tmp_path):
    e, sent = setup(tmp_path)
    assert not e.settings.auto_balancing
    assert e.set_pack(PACKS[2], None, None, None, None, None, True) is None
    for t, power in ((T0, 5000.0), (T0 + 60, 3000.0)):  # charging
        feed(e, t, ctrl_power=power, ctrl_soc=90.0)
        run(e, t)
    for t in (T0 + 120, T0 + 250):  # stopped, but the controller says 90 %: waits
        feed(e, t, ctrl_power=0.0, ctrl_soc=90.0)
        run(e, t)
    assert e.session is None and e.packs[PACKS[2]].balance_next
    for t, power, soc in ((T0 + 300, 4000.0, 97.0), (T0 + 400, 50.0, 100.0), (T0 + 530, 50.0, 100.0)):
        feed(e, t, ctrl_power=power, ctrl_soc=soc, **{PACKS[2]: {"soc": 80.0}})  # the pack's BMS says 80: not used
        run(e, t)
    assert e.session and e.session["pack"] == PACKS[2] and e.session["by"] == "next charge"
    assert not e.packs[PACKS[2]].balance_next  # once
    drain(e, T0 + 531)
    assert (PACKS[2], "STARTBALANCING", "1") in sent.commands()


def test_a_pack_left_out_of_auto_balancing_is_never_planned(tmp_path):
    e, _ = setup(tmp_path)
    m0, m2 = e.models[PACKS[0]], e.models[PACKS[2]]
    m0.delta_daily = [{"date": "a", "mv": 30, "t": T0}, {"date": "b", "mv": 32, "t": T0}]
    m2.delta_daily = [{"date": "a", "mv": 20, "t": T0}, {"date": "b", "mv": 21, "t": T0}]
    assert e._candidate(T0)[0].topic == PACKS[0]
    e.set_pack(PACKS[0], None, None, None, None, False)
    assert e._candidate(T0)[0].topic == PACKS[2]
    e.save()
    e2 = Engine(Store(tmp_path))
    assert e2.packs[PACKS[0]].auto_allowed is False and e2.packs[PACKS[2]].auto_allowed
    assert e.set_pack(PACKS[0], None, None, None, None, "yes") is not None  # must be true or false


def test_calibrate_to_the_bms_sets_the_count_to_the_bms_figure_and_keeps_the_swing(tmp_path):
    e, _ = setup(tmp_path)
    run(e, T0)
    for p in PACKS:
        m = e.models[p]
        m.energy_wh = 1000.0
        m.swing = {"from": "full", "net_wh": -5000.0, "t": T0, "broken": False, "learned": False}
    assert e.action("calibrate_bms", now=T0 + 1) is None
    for p in PACKS:
        pack = e.packs[p]
        assert e.models[p].anchor == "bms"
        assert abs(e.energy_kwh(pack) - e.bms_energy_kwh(pack)) < 0.001
        assert e.models[p].swing["net_wh"] == -5000.0  # what is learned from is not touched
    assert any("calibrated to the BMS" in x["message"] for x in e.events)


def test_the_controllers_scaling_gives_the_capacity_and_the_bms_figures_its_scale(tmp_path):
    e, _ = setup(tmp_path)
    real = e.system(T0)["capacity_online_kwh"]
    assert e.update_settings({"controller_min_soc": -11}) and e.update_settings({"controller_min_soc": -5}) == []
    for p in PACKS:
        e.on_mqtt(f"{p}/info", raw(info(soc=5.0, SOC=5.0)), T0 + 5)
    s = e.system(T0 + 5)
    assert abs(s["capacity_online_kwh"] - real * 1.05) < 0.05
    assert abs(s["bms_kwh"] / s["capacity_online_kwh"] - 10 / 105) < 0.001  # the controller shows a real 5 % as 9.52 %
    # Its remaining energy (36.08 kWh) is above the real 0 %: the 5 % below that is added
    assert abs(s["controller_kwh"] - (36.08 + real * 0.05)) < 0.05
    assert e.action("calibrate_bms", now=T0 + 6) is None
    assert abs(e.system(T0 + 6)["stored_soc"] - 9.5) < 0.1


def test_after_a_restart_the_figures_hold_until_the_packs_are_heard(tmp_path):
    e, _ = setup(tmp_path)
    for p in PACKS:
        e.models[p].bms_ratio = [15000.0] * 3  # a capacity the model remembers, as after the first day
    before = e.system(T0)
    e.save(T0)
    e2 = Engine(Store(tmp_path), now=T0 + 12)
    shown = e2.snapshot(T0 + 13)["system"]
    for key in ("stored_kwh", "stored_soc", "capacity_online_kwh"):
        assert shown[key] == before[key] > 0
    assert shown["packs_out"] == [] and shown["capacity_missing_kwh"] == 0
    assert e2.system(T0 + 13)["stored_kwh"] == 0  # the decisions only use what is heard
    # One pack is heard: the two others are still held, then an offline one drops out
    e2.on_mqtt(f"{PACKS[0]}/info", raw(info()), T0 + 14)
    assert e2.snapshot(T0 + 14)["system"]["capacity_online_kwh"] == before["capacity_online_kwh"]
    e2.on_mqtt(f"{PACKS[1]}/status", b"offline", T0 + 15)
    assert e2.snapshot(T0 + 15)["system"]["packs_held"] == [PACKS[1]]  # its 5 minutes run on through the restart
    # A save before the packs are heard keeps them for the next restart
    e3 = Engine(Store(tmp_path), now=T0 + 20)
    e3.save(T0 + 21)
    assert Engine(Store(tmp_path), now=T0 + 30).snapshot(T0 + 31)["system"]["stored_kwh"] == before["stored_kwh"]


def test_without_a_pack_in_the_figures_are_unknown_not_zero(tmp_path):
    e, _ = setup(tmp_path)
    e.save(T0)
    late = Engine(Store(tmp_path), now=T0 + 12).snapshot(T0 + 12 + 121)["system"]  # never heard within 2 minutes
    long_off = Engine(Store(tmp_path), now=T0 + 3600).snapshot(T0 + 3601)["system"]  # stopped for an hour
    for p in PACKS:
        e.on_mqtt(f"{p}/status", b"offline", T0 + 1)
    for s in (late, long_off, e.snapshot(T0 + 1)["system"]):
        for key in ("stored_kwh", "stored_soc", "capacity_online_kwh", "reserve_kwh", "stored_usable_kwh", "usable_online_kwh"):
            assert s[key] is None
        assert len(s["packs_out"]) == 3 and s["capacity_missing_kwh"] == s["capacity_total_kwh"] > 0
