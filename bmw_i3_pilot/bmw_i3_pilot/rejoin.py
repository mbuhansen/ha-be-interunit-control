"""Rejoin assist: a pack whose voltage is far from the others (after a balancing it stands high) is not let onto the
DC link - the emulator only closes its contactors within 1.5 V of the main pack. The way it can be done today:

- discharging, the odd pack high: pause the controller, open the contactors of the others (STOP), resume. The high
  pack is discharged alone down towards the others; at a small gap the others are let in again (RESUME).
- charging, the odd pack high: the other way round - open the high pack, let the others charge up towards it.
- the odd pack low: mirrored (discharging opens the low pack, charging opens the others).

Every way out - done, timeout, a change of direction, a pack going away, abort - ends with every pack RESUMEd.
The machine only returns commands; the engine sends them, a few seconds apart, in order."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import mean
from typing import Any

from .settings import Settings

DIRECTION_W = 300.0  # below this the direction is not clear enough to act on
FLIP_S = 120.0  # the direction has to stay reversed this long before it counts
VERIFY_S = 600.0  # after RESUME the packs have this long to join
VERIFY_MIN_S = 90.0  # and must look joined this long (the engine needs 60 s to call a pack waiting again)
KEPT_IDLE_S = 600.0  # the packs left in carry no current this long: the load is not on them, give up
CONTROLLER_GONE_S = 120.0
CARRY_A = 0.3  # a pack carrying at least this is on the DC link


@dataclass
class PackView:
    topic: str
    online: bool
    voltage: float | None
    joined: bool
    faulted: bool
    sleeping: bool
    current: float | None = None


@dataclass
class Command:
    topic: str
    command: str  # PAUSE, RESUME, STOP, STARTBALANCING, STOPBALANCING
    payload: str = "PRESS"
    at: float = 0.0  # when it was queued

    def to_dict(self) -> dict[str, Any]:
        return {"topic": self.topic, "command": self.command, "payload": self.payload, "at": self.at}


def restore_all(packs: list[PackView], controller: str | None) -> list[Command]:
    """Back to normal: every pack allowed in again, the controller running."""
    cmds: list[Command] = []
    if controller:
        cmds.append(Command(controller, "PAUSE"))
    cmds += [Command(p.topic, "RESUME") for p in packs]
    if controller:
        cmds.append(Command(controller, "RESUME"))
    return cmds


class Rejoin:
    def __init__(self, state: dict[str, Any] | None = None) -> None:
        s = state or {}
        self.phase: str = s.get("phase", "idle")  # idle, direction, wait_gap, verify
        self.pack: str | None = s.get("pack")
        self.isolated: list[str] = list(s.get("isolated", []))
        self.direction: str | None = s.get("direction")
        self.started: float | None = s.get("started")
        self.phase_at: float | None = s.get("phase_at")
        self.flip_since: float | None = None
        self.kept_idle_since: float | None = None
        self.controller_gone_since: float | None = None
        self.result: str | None = s.get("result")
        self.result_at: float | None = s.get("result_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "pack": self.pack,
            "isolated": self.isolated,
            "direction": self.direction,
            "started": self.started,
            "phase_at": self.phase_at,
            "result": self.result,
            "result_at": self.result_at,
        }

    @property
    def active(self) -> bool:
        return self.phase != "idle"

    def _finish(self, result: str, now: float) -> None:
        self.phase, self.pack, self.isolated, self.direction = "idle", None, [], None
        self.started = self.phase_at = self.flip_since = None
        self.kept_idle_since = self.controller_gone_since = None
        self.result, self.result_at = result, now

    def start(self, pack: str, packs: list[PackView], controller: str | None, controller_online: bool, now: float) -> str | None:
        """Begin for the pack that waits. Returns why it cannot, or None."""
        if self.active:
            return "rejoin assist is already running"
        if not controller or not controller_online:
            return "the controller is not online"
        target = next((p for p in packs if p.topic == pack), None)
        others = [p for p in packs if p.topic != pack]
        if target is None:
            return "unknown pack"
        if not others:
            return "there is no other pack to join"
        for p in packs:
            if not p.online or p.faulted or p.sleeping or p.voltage is None:
                return f"{p.topic} is not ready (offline, fault, asleep or no voltage)"
        self.phase, self.pack, self.isolated, self.direction = "direction", pack, [], None
        self.started = self.phase_at = now
        self.result = None
        return None

    def abort(self, reason: str, packs: list[PackView], controller: str | None, now: float) -> list[Command]:
        was_active = self.active
        self._finish(f"aborted: {reason}", now)
        return restore_all(packs, controller) if was_active else []

    def step(
        self,
        packs: list[PackView],
        controller: str | None,
        controller_power: float | None,
        now: float,
        settings: Settings,
        controller_online: bool = True,
    ) -> tuple[list[str], list[Command]]:
        """One look at the situation. Returns messages and the commands to send."""
        if not self.active or self.pack is None or self.started is None:
            return [], []
        timeout = settings.rejoin_timeout_h * 3600.0
        target = next((p for p in packs if p.topic == self.pack), None)
        others = [p for p in packs if p.topic != self.pack]
        if target is None or not others:
            return ["rejoin assist stopped: the pack is gone"], self.abort("the pack is gone", packs, controller, now)
        if now - self.started > timeout:
            return [f"rejoin assist gave up after {settings.rejoin_timeout_h:.0f} h"], self.abort("timeout", packs, controller, now)
        if any(p.faulted for p in packs):
            return ["rejoin assist stopped: a pack reports a fault"], self.abort("a pack reports a fault", packs, controller, now)
        if controller_online:
            self.controller_gone_since = None
        else:
            self.controller_gone_since = self.controller_gone_since or now
            if now - self.controller_gone_since >= CONTROLLER_GONE_S:
                return ["rejoin assist stopped: the controller is offline"], self.abort("the controller is offline", packs, controller, now)

        voltages = [p.voltage for p in others if p.voltage is not None]
        if target.voltage is None or not voltages:
            return [], []
        gap = target.voltage - mean(voltages)

        if self.phase == "direction":
            if abs(gap) <= settings.rejoin_gap_v:
                self.phase, self.phase_at = "verify", now
                return [f"gap {gap:+.1f} V is small already, waiting for the pack to join"], [Command(self.pack, "RESUME")]
            if controller_power is None or abs(controller_power) < DIRECTION_W:
                return [], []  # wait for a clear charge or discharge
            direction = "charge" if controller_power > 0 else "discharge"
            high = gap > 0
            # Move the odd pack towards the others: discharging lowers whoever carries the load, charging raises it
            isolate_others = (direction == "discharge" and high) or (direction == "charge" and not high)
            isolate = [p.topic for p in others] if isolate_others else [self.pack]
            keep = [p for p in packs if p.topic not in isolate]
            if not keep or not all(p.online and not p.faulted and not p.sleeping for p in keep):
                return ["rejoin assist stopped: no healthy pack to carry the load"], self.abort("no healthy pack to carry the load", packs, controller, now)
            self.direction, self.isolated = direction, isolate
            self.phase, self.phase_at = "wait_gap", now
            cmds = [Command(controller, "PAUSE")] if controller else []
            cmds += [Command(t, "STOP") for t in isolate]
            cmds += [Command(p.topic, "RESUME") for p in keep]
            if controller:
                cmds.append(Command(controller, "RESUME"))
            msg = f"rejoin assist ({direction}, gap {gap:+.1f} V): opened {', '.join(isolate)}"
            return [msg], cmds

        if self.phase == "wait_gap":
            kept = [p for p in packs if p.topic not in self.isolated]
            if not all(p.online and not p.faulted and not p.sleeping for p in kept):
                return ["rejoin assist stopped: a pack carrying the load went away"], self.abort("a pack carrying the load went away", packs, controller, now)
            if any(abs(p.current or 0.0) >= CARRY_A for p in kept):
                self.kept_idle_since = None
            else:
                self.kept_idle_since = self.kept_idle_since or now
                if now - self.kept_idle_since >= KEPT_IDLE_S:
                    return ["rejoin assist stopped: the packs left in carry no current"], self.abort("the packs left in carry no current", packs, controller, now)
            if controller_power is not None and abs(controller_power) >= DIRECTION_W:
                now_dir = "charge" if controller_power > 0 else "discharge"
                if now_dir != self.direction:
                    self.flip_since = self.flip_since or now
                    if now - self.flip_since >= FLIP_S:
                        return ["rejoin assist stopped: the direction changed"], self.abort("the direction changed", packs, controller, now)
                else:
                    self.flip_since = None
            if abs(gap) <= settings.rejoin_gap_v:
                cmds = [Command(t, "RESUME") for t in self.isolated]
                self.phase, self.phase_at = "verify", now
                return [f"gap down to {gap:+.1f} V: letting {', '.join(self.isolated)} in again"], cmds
            return [], []

        if self.phase == "verify":
            settled = self.phase_at is not None and now - self.phase_at >= VERIFY_MIN_S
            if settled and all(p.joined for p in packs):
                self._finish("done", now)
                return ["rejoin assist done: all packs are in"], []
            if self.phase_at is not None and now - self.phase_at > VERIFY_S:
                return ["rejoin assist: the packs did not join in time"], self.abort("the packs did not join in time", packs, controller, now)
            return [], []

        return [], []
