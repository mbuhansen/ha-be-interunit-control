from be_interunit_control.rejoin import PackView, Rejoin
from be_interunit_control.settings import Settings

T0 = 1_800_000_000.0
CTRL = "battery-emulator-d288"


def views(v1, v2, v3, joined=(True, True, True), online=(True, True, True), current=(-8.0, -8.0, -8.0)):
    return [
        PackView("p1", online[0], v1, joined[0], False, False, current[0]),
        PackView("p2", online[1], v2, joined[1], False, False, current[1]),
        PackView("p3", online[2], v3, joined[2], False, False, current[2]),
    ]


def cmds(lst):
    return [(c.topic, c.command) for c in lst]


def test_discharging_high_pack_isolates_the_others_then_lets_them_in():
    s = Settings()
    r = Rejoin()
    assert r.start("p1", views(400, 385, 385, joined=(False, True, True)), CTRL, True, T0) is None
    msgs, out = r.step(views(400, 385, 385, joined=(False, True, True)), CTRL, -3000, T0 + 5, s)
    assert cmds(out) == [(CTRL, "PAUSE"), ("p2", "STOP"), ("p3", "STOP"), ("p1", "RESUME"), (CTRL, "RESUME")]
    assert r.phase == "wait_gap"
    _, out = r.step(views(392, 386, 386, joined=(True, False, False)), CTRL, -3000, T0 + 600, s)
    assert out == []
    _, out = r.step(views(386.8, 386, 386, joined=(True, False, False)), CTRL, -3000, T0 + 1200, s)
    assert cmds(out) == [("p2", "RESUME"), ("p3", "RESUME")]
    _, out = r.step(views(386, 386, 386), CTRL, -3000, T0 + 1300, s)
    assert r.phase == "idle" and r.result == "done"


def test_charging_high_pack_isolates_the_high_pack():
    s = Settings()
    r = Rejoin()
    r.start("p1", views(400, 385, 385, joined=(False, True, True)), CTRL, True, T0)
    _, out = r.step(views(400, 385, 385, joined=(False, True, True)), CTRL, 4000, T0 + 5, s)
    assert cmds(out) == [(CTRL, "PAUSE"), ("p1", "STOP"), ("p2", "RESUME"), ("p3", "RESUME"), (CTRL, "RESUME")]


def test_waits_for_a_clear_direction():
    s = Settings()
    r = Rejoin()
    r.start("p1", views(400, 385, 385), CTRL, True, T0)
    _, out = r.step(views(400, 385, 385), CTRL, 50, T0 + 5, s)
    assert out == [] and r.phase == "direction"


def test_direction_flip_aborts_and_resumes_everything():
    s = Settings()
    r = Rejoin()
    r.start("p1", views(400, 385, 385), CTRL, True, T0)
    r.step(views(400, 385, 385), CTRL, -3000, T0 + 5, s)
    r.step(views(398, 385, 385), CTRL, 3000, T0 + 100, s)
    _, out = r.step(views(398, 385, 385), CTRL, 3000, T0 + 300, s)
    assert cmds(out) == [(CTRL, "PAUSE"), ("p1", "RESUME"), ("p2", "RESUME"), ("p3", "RESUME"), (CTRL, "RESUME")]
    assert r.phase == "idle" and r.result.startswith("aborted")


def test_timeout_aborts():
    s = Settings()
    r = Rejoin()
    r.start("p1", views(400, 385, 385), CTRL, True, T0)
    r.step(views(400, 385, 385), CTRL, -3000, T0 + 5, s)
    _, out = r.step(views(399, 385, 385), CTRL, -3000, T0 + 6 * 3600 + 10, s)
    assert ("p2", "RESUME") in cmds(out) and r.phase == "idle"


def test_carrying_pack_going_offline_aborts():
    s = Settings()
    r = Rejoin()
    r.start("p1", views(400, 385, 385), CTRL, True, T0)
    r.step(views(400, 385, 385), CTRL, -3000, T0 + 5, s)
    _, out = r.step(views(399, 385, 385, online=(False, True, True)), CTRL, -3000, T0 + 60, s)
    assert ("p2", "RESUME") in cmds(out) and r.phase == "idle"


def test_refuses_without_controller_or_with_a_pack_offline():
    r = Rejoin()
    assert r.start("p1", views(400, 385, 385), None, False, T0) is not None
    assert r.start("p1", views(400, 385, 385, online=(True, False, True)), CTRL, True, T0) is not None
    assert not r.active


def test_verify_waits_before_calling_it_done():
    s = Settings()
    r = Rejoin()
    r.start("p1", views(386, 385, 385), CTRL, True, T0)
    r.step(views(386, 385, 385), CTRL, -3000, T0 + 5, s)
    assert r.phase == "verify"
    r.step(views(386, 385, 385), CTRL, -3000, T0 + 30, s)
    assert r.phase == "verify"  # too soon: the engine needs a minute to see a pack waiting
    r.step(views(386, 385, 385), CTRL, -3000, T0 + 120, s)
    assert r.result == "done"


def test_kept_packs_carrying_nothing_aborts():
    s = Settings()
    r = Rejoin()
    r.start("p1", views(400, 385, 385), CTRL, True, T0)
    r.step(views(400, 385, 385), CTRL, -3000, T0 + 5, s)
    assert r.phase == "wait_gap"
    idle = (0.0, 0.0, 0.0)
    r.step(views(400, 385, 385, current=idle), CTRL, -3000, T0 + 10, s)
    _, out = r.step(views(400, 385, 385, current=idle), CTRL, -3000, T0 + 700, s)
    assert r.result.startswith("aborted") and ("p2", "RESUME") in cmds(out)


def test_controller_offline_aborts():
    s = Settings()
    r = Rejoin()
    r.start("p1", views(400, 385, 385), CTRL, True, T0)
    r.step(views(400, 385, 385), CTRL, -3000, T0 + 5, s)
    r.step(views(400, 385, 385), CTRL, None, T0 + 10, s, controller_online=False)
    _, out = r.step(views(400, 385, 385), CTRL, None, T0 + 200, s, controller_online=False)
    assert r.result.startswith("aborted") and (CTRL, "RESUME") in cmds(out)
