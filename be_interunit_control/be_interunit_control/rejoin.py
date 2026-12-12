"""Rejoin assist: make the pack with the highest voltage the main pack, and let the controller do the rest.

The controller emulator joins packs itself: from a 1.8 V gap it runs a pre-join, discharging the highest pack down to
0.5 V before it closes the next one in. What it cannot do is change which pack is the main pack. So, while the
system discharges:

1. PAUSE the controller, STOP every pack (all contactors open),
2. RESUME the highest pack, RESUME the controller: it comes in as the main pack,
3. once it carries current, RESUME the others. They wait until the controller lets them in.

If the highest pack is not in within 10 minutes, a pack goes away or faults, or the controller is gone, every pack and
the controller are RESUMEd. The machine only returns commands; the engine sends them, a few seconds apart, in order."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DISCHARGE_W = 300.0  # only while the system discharges at least this much (positive power is charging)
MAIN_JOIN_S = 600.0  # the highest pack must be in as the main pack within this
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
        self.phase: str = s.get("phase", "idle")  # idle, wait_main
        self.pack: str | None = s.get("pack")  # the highest pack, becoming the main pack
        self.isolated: list[str] = list(s.get("isolated", []))  # the others, opened until it is in
        self.started: float | None = s.get("started")
        self.controller_gone_since: float | None = None
        self.result: str | None = s.get("result")
        self.result_at: float | None = s.get("result_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "pack": self.pack,
            "isolated": self.isolated,
            "started": self.started,
            "result": self.result,
            "result_at": self.result_at,
        }

    @property
    def active(self) -> bool:
        return self.phase != "idle"

    def _finish(self, result: str, now: float) -> None:
        self.phase, self.pack, self.isolated, self.started = "idle", None, [], None
        self.controller_gone_since = None
        self.result, self.result_at = result, now

    def start(
        self,
        packs: list[PackView],
        controller: str | None,
        controller_online: bool,
        controller_power: float | None,
        now: float,
    ) -> tuple[str | None, list[Command]]:
        """Make the highest pack the main pack. Returns why it cannot, or None and the commands to send."""
        if self.active:
            return "rejoin assist is already running", []
        if not controller or not controller_online:
            return "the controller is not online", []
        if len(packs) < 2:
            return "there is no other pack", []
        for p in packs:
            if not p.online or p.faulted or p.sleeping or p.voltage is None:
                return f"{p.topic} is not ready (offline, fault, asleep or no voltage)", []
        if controller_power is None or controller_power > -DISCHARGE_W:
            return "only while the system discharges (charging would push the main pack further up)", []
        highest = max(packs, key=lambda p: p.voltage or 0.0)
        if highest.joined and abs(highest.current or 0.0) >= CARRY_A:
            return f"{highest.topic}, the highest pack, is in already", []
        others = [p.topic for p in packs if p.topic != highest.topic]
        self.phase, self.pack, self.isolated = "wait_main", highest.topic, others
        self.started = now
        self.result = None
        cmds = [Command(controller, "PAUSE")]
        cmds += [Command(p.topic, "STOP") for p in packs]
        cmds += [Command(highest.topic, "RESUME"), Command(controller, "RESUME")]
        return None, cmds

    def abort(self, reason: str, packs: list[PackView], controller: str | None, now: float) -> list[Command]:
        was_active = self.active
        self._finish(f"aborted: {reason}", now)
        return restore_all(packs, controller) if was_active else []

    def step(
        self, packs: list[PackView], controller: str | None, now: float, controller_online: bool = True
    ) -> tuple[list[str], list[Command]]:
        """One look at the situation. Returns messages and the commands to send."""
        if not self.active or self.pack is None or self.started is None:
            return [], []
        main = next((p for p in packs if p.topic == self.pack), None)
        if main is None or not main.online:
            return ["rejoin assist stopped: the highest pack went away"], self.abort("the highest pack went away", packs, controller, now)
        if any(p.faulted for p in packs):
            return ["rejoin assist stopped: a pack reports a fault"], self.abort("a pack reports a fault", packs, controller, now)
        if controller_online:
            self.controller_gone_since = None
        else:
            self.controller_gone_since = self.controller_gone_since or now
            if now - self.controller_gone_since >= CONTROLLER_GONE_S:
                return ["rejoin assist stopped: the controller is offline"], self.abort("the controller is offline", packs, controller, now)
        if main.joined and abs(main.current or 0.0) >= CARRY_A:
            others = list(self.isolated)
            self._finish("done", now)
            return [f"{main.topic} is in as the main pack: letting the others in"], [Command(t, "RESUME") for t in others]
        if now - self.started > MAIN_JOIN_S:
            return ["rejoin assist stopped: the highest pack did not come in within 10 minutes"], self.abort(
                "the highest pack did not come in within 10 minutes", packs, controller, now
            )
        return [], []
