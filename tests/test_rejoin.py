from be_interunit_control.rejoin import Command, PackView, Rejoin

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


def started(at=T0):
    r = Rejoin()
    error, out = r.start(views(400, 385, 386, joined=(False, True, True)), CTRL, True, DISCHARGE, at)
    assert error is None
    return r, out


def test_pause_then_stop_then_resume_the_controller():
    r, out = started()
    assert cmds(out) == [(CTRL, "PAUSE")] and r.phase == "pausing" and r.pack == "p1"
    # The 5 s count from when PAUSE went out, not from when it was queued
    assert r.step(views(400, 385, 386, joined=(False, True, True)), CTRL, T0 + 20) == ([], [])
    r.sent(Command(CTRL, "PAUSE"), T0 + 20)
    _, out = r.step(views(400, 385, 386, joined=(False, True, True)), CTRL, T0 + 24)
    assert out == []
    _, out = r.step(views(400, 385, 386, joined=(False, True, True), current=(0, 0, 0)), CTRL, T0 + 25)
    assert cmds(out) == [(CTRL, "STOP")] and r.phase == "opening"
    r.sent(Command(CTRL, "STOP"), T0 + 26)
    # Empty, but not yet 10 s after STOP
    _, out = r.step(views(400, 385, 386, joined=(False, False, False), current=(0, 0, 0)), CTRL, T0 + 30)
    assert out == []
    # 10 s, but a pack still carries current
    _, out = r.step(views(400, 385, 386, current=(0, -5.0, 0)), CTRL, T0 + 40)
    assert out == []
    _, out = r.step(views(400, 385, 386, joined=(False, False, False), current=(0, 0, 0)), CTRL, T0 + 41)
    assert cmds(out) == [(CTRL, "RESUME")] and r.phase == "closing"
    r.sent(Command(CTRL, "RESUME"), T0 + 42)
    _, out = r.step(views(400, 385, 386, joined=(False, False, False), current=(0, 0, 0)), CTRL, T0 + 60)
    assert out == [] and r.active
    msgs, out = r.step(views(399, 385, 386, joined=(True, False, False), current=(-20.0, 0, 0)), CTRL, T0 + 70)
    assert out == [] and r.result == "done" and not r.active and "main pack" in msgs[0]


def test_packs_are_never_commanded():
    r, out = started()
    assert all(c.topic == CTRL for c in out) and r.isolated == []
    assert r.sent(Command("p1", "PAUSE"), T0 + 1) is None and r.sent_at is None  # not the controller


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


def test_not_sent_in_time_resumes_the_controller():
    r, _ = started()
    msgs, out = r.step(views(400, 385, 386, joined=(False, True, True)), CTRL, T0 + 61)
    assert cmds(out) == [(CTRL, "RESUME")] and not r.active and "sent" in msgs[0]


def test_current_after_stop_resumes_the_controller():
    r, _ = started()
    r.sent(Command(CTRL, "PAUSE"), T0)
    r.step(views(400, 385, 386, joined=(False, True, True)), CTRL, T0 + 5)
    r.sent(Command(CTRL, "STOP"), T0 + 6)
    _, out = r.step(views(400, 385, 386, current=(0, -5.0, -5.0)), CTRL, T0 + 60)
    assert out == [] and r.active
    msgs, out = r.step(views(400, 385, 386, current=(0, -5.0, -5.0)), CTRL, T0 + 67)
    assert cmds(out) == [(CTRL, "RESUME")] and not r.active and r.result.startswith("aborted")


def test_main_not_in_within_10_minutes_ends_without_commands():
    r, _ = started()
    r.sent(Command(CTRL, "PAUSE"), T0)
    r.step(views(400, 385, 386, joined=(False, True, True)), CTRL, T0 + 5)
    r.sent(Command(CTRL, "STOP"), T0 + 5)
    r.step(views(400, 385, 386, current=(0, 0, 0)), CTRL, T0 + 15)
    r.sent(Command(CTRL, "RESUME"), T0 + 15)
    msgs, out = r.step(views(400, 385, 386, current=(0, 0, 0)), CTRL, T0 + 15 + 601)
    assert out == [] and not r.active and "10 minutes" in r.result


def test_fault_or_abort_resumes_the_controller():
    r, _ = started()
    _, out = r.step(views(400, 385, 386, faulted=(False, True, False)), CTRL, T0 + 1)
    assert cmds(out) == [(CTRL, "RESUME")] and not r.active
    r, _ = started()
    assert cmds(r.abort("abort pressed", [], None, T0 + 1)) == [(CTRL, "RESUME")]
    assert Rejoin().abort("x", [], CTRL, T0) == []  # nothing to undo when idle


def test_controller_offline_for_two_minutes_stops():
    r, _ = started()
    r.sent(Command(CTRL, "PAUSE"), T0)
    _, out = r.step(views(400, 385, 386, joined=(False, True, True)), CTRL, T0 + 1, controller_online=False)
    assert out == [] and r.active
    _, out = r.step(views(400, 385, 386, joined=(False, True, True)), CTRL, T0 + 121, controller_online=False)
    assert cmds(out) == [(CTRL, "RESUME")] and not r.active


def test_state_survives_a_round_trip():
    r, _ = started()
    r.sent(Command(CTRL, "PAUSE"), T0 + 1)
    r2 = Rejoin(r.to_dict())
    assert (r2.phase, r2.pack, r2.controller, r2.sent_at) == ("pausing", "p1", CTRL, T0 + 1)
