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
    e.forecast_at = T0
    feed(e, T0, **{PACKS[0]: {"soc": 97}})
    drain(e, T0)
    assert e.plan and e.plan["window"] is not None
    assert e.plan.get("would_start")
    assert sent.items == []
    e.settings.auto_balancing = True
    drain(e, T0 + 40)
    assert (PACKS[0], "STARTBALANCING", "1") in sent.commands()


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

    s = Settings.from_dict({"auto_balancing": True, "predbat_soc_entity": "sensor.x", "balancing_hours": 10})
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
    feed(e, T0 + 340, ctrl_soc=5.0, ctrl_power=0)
    run(e, T0 + 340)
    assert all(e.models[p].energy_wh == 0 and e.models[p].anchor == "empty" for p in PACKS)
    sysfig = e.system(T0 + 340)
    # Predbat's scale: at the inverter's minimum the stored energy is its reserve, 5 % of the capacity
    assert sysfig["stored_kwh"] == sysfig["reserve_kwh"] > 0
    assert abs(sysfig["reserve_kwh"] - sysfig["capacity_online_kwh"] * 0.05) < 0.02
    assert sysfig["stored_usable_kwh"] == 0 and sysfig["stored_soc"] == 5.0
    assert e.stop_done["empty"]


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
