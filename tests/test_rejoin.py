from be_interunit_control.rejoin import PackView, Rejoin

T0 = 1_800_000_000.0
CTRL = "battery-emulator-d288"
DISCHARGE = -3000.0


def views(v1, v2, v3, joined=(True, True, True), current=(0.0, -8.0, -8.0), online=(True, True, True), faulted=(False, False, False)):
    return [
        PackView("p1", online[0], v1, joined[0], faulted[0], False, current[0]),
        PackView("p2", online[1], v2, joined[1], faulted[1], False, current[1]),
        PackView("p3", online[2], v3, joined[2], faulted[2], False, current[2]),
    ]


def cmds(lst):
    return [(c.topic, c.command) for c in lst]


def test_highest_pack_becomes_the_main_pack_then_the_others_are_let_in():
    r = Rejoin()
    error, out = r.start(views(400, 385, 386, joined=(False, True, True)), CTRL, True, DISCHARGE, T0)
    assert error is None
    assert cmds(out) == [
        (CTRL, "PAUSE"), ("p1", "STOP"), ("p2", "STOP"), ("p3", "STOP"), ("p1", "RESUME"), (CTRL, "RESUME"),
    ]
    assert r.pack == "p1" and r.isolated == ["p2", "p3"]
    _, out = r.step(views(400, 385, 386, joined=(False, False, False), current=(0.0, 0.0, 0.0)), CTRL, T0 + 30)
    assert out == [] and r.active
    msgs, out = r.step(views(399, 385, 386, joined=(True, False, False), current=(-20.0, 0.0, 0.0)), CTRL, T0 + 60)
    assert cmds(out) == [("p2", "RESUME"), ("p3", "RESUME")]  # the controller lets them in with its pre-join
    assert r.result == "done" and not r.active


def test_the_highest_is_picked_whatever_pack_waits():
    r = Rejoin()
    error, out = r.start(views(385, 401, 386, joined=(True, False, True), current=(-8.0, 0.0, -8.0)), CTRL, True, DISCHARGE, T0)
    assert error is None and r.pack == "p2"


def test_only_while_discharging():
    r = Rejoin()
    error, out = r.start(views(400, 385, 386, joined=(False, True, True)), CTRL, True, 2000.0, T0)
    assert "discharges" in error and out == [] and not r.active
    error, _ = r.start(views(400, 385, 386, joined=(False, True, True)), CTRL, True, None, T0)
    assert error is not None


def test_refused_when_the_highest_is_in_already_or_a_pack_is_not_ready():
    r = Rejoin()
    error, _ = r.start(views(400, 385, 386, current=(-8.0, -8.0, -8.0)), CTRL, True, DISCHARGE, T0)
    assert "in already" in error
    error, _ = r.start(views(400, 385, 386, joined=(False, True, True), online=(True, False, True)), CTRL, True, DISCHARGE, T0)
    assert "not ready" in error
    error, _ = r.start(views(400, 385, 386, joined=(False, True, True)), CTRL, False, DISCHARGE, T0)
    assert "controller" in error


def test_not_in_within_10_minutes_lets_everything_in_again():
    r = Rejoin()
    r.start(views(400, 385, 386, joined=(False, True, True)), CTRL, True, DISCHARGE, T0)
    idle = views(400, 385, 386, joined=(False, False, False), current=(0.0, 0.0, 0.0))
    _, out = r.step(idle, CTRL, T0 + 599)
    assert out == []
    msgs, out = r.step(idle, CTRL, T0 + 601)
    assert cmds(out) == [(CTRL, "PAUSE"), ("p1", "RESUME"), ("p2", "RESUME"), ("p3", "RESUME"), (CTRL, "RESUME")]
    assert r.result.startswith("aborted")


def test_fault_or_controller_gone_aborts():
    r = Rejoin()
    r.start(views(400, 385, 386, joined=(False, True, True)), CTRL, True, DISCHARGE, T0)
    _, out = r.step(views(400, 385, 386, faulted=(False, True, False)), CTRL, T0 + 10)
    assert r.result.startswith("aborted") and (CTRL, "RESUME") in cmds(out)
    r = Rejoin()
    r.start(views(400, 385, 386, joined=(False, True, True)), CTRL, True, DISCHARGE, T0)
    idle = views(400, 385, 386, joined=(False, False, False), current=(0.0, 0.0, 0.0))
    r.step(idle, CTRL, T0 + 10, controller_online=False)
    _, out = r.step(idle, CTRL, T0 + 200, controller_online=False)
    assert r.result.startswith("aborted") and ("p2", "RESUME") in cmds(out)
