"""Rejoin assist: let the controller make the pack with the highest voltage the main pack.

The controller emulator (Inter-unit, CONTROLLER-CAN.cpp) closes the highest pack first - plus every pack within 1.5 V
of it - whenever the DC bus is empty, as it does after its start-up grace period. The others then come in by its
pre-join (from a 1.8 V gap, with load). An equipment stop on the controller opens every contactor and resets the
permissions; the RESUME after it finds the bus empty. So, while the system discharges:

1. PAUSE the controller (power to 0) and wait 5 s after it was sent, so the inverter stops discharging,
2. STOP the controller: it opens every contactor,
3. wait until every pack carries no current, at least 10 s after the STOP: the bus must be empty,
4. RESUME the controller: it closes the highest pack first and lets the others in by pre-join.

The packs themselves are never commanded. If the bus is not empty within 60 s, the highest pack is not in within
10 minutes, a pack faults or the controller goes away, the controller is RESUMEd. The machine only returns commands;
the engine sends them and reports back when each one went out (sent)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DISCHARGE_W = 300.0  # only while the system discharges at least this much (positive power is charging)
PAUSE_WAIT_S = 5.0  # after PAUSE went out: time for the inverter to stop discharging before STOP
EMPTY_MIN_S = 10.0  # after STOP went out: at least this long, with no pack carrying current, before RESUME
EMPTY_TIMEOUT_S = 60.0  # the bus must be empty within this after STOP
MAIN_JOIN_S = 600.0  # the highest pack must be in within this after RESUME
SEND_TIMEOUT_S = 60.0  # a command not sent within this (MQTT down): give up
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
        self.phase: str = s.get("phase", "idle")  # idle, pausing, opening, closing
        self.pack: str | None = s.get("pack")  # the highest pack
        self.controller: str | None = s.get("controller")
        self.started: float | None = s.get("started")
        self.phase_at: float | None = s.get("phase_at")  # when this phase's command was queued
        self.sent_at: float | None = s.get("sent_at")  # when it went out
        self.controller_gone_since: float | None = None
        self.result: str | None = s.get("result")
        self.result_at: float | None = s.get("result_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "pack": self.pack,
            "controller": self.controller,
            "started": self.started,
            "phase_at": self.phase_at,
            "sent_at": self.sent_at,
            "result": self.result,
            "result_at": self.result_at,
        }

    @property
    def active(self) -> bool:
        return self.phase != "idle"

    @property
    def isolated(self) -> list[str]:
        return []  # the packs are never commanded

    def _finish(self, result: str, now: float) -> None:
        self.phase, self.pack, self.controller = "idle", None, None
        self.started = self.phase_at = self.sent_at = self.controller_gone_since = None
        self.result, self.result_at = result, now

    def _next(self, phase: str, now: float) -> None:
        self.phase, self.phase_at, self.sent_at = phase, now, None

    def start(
        self,
        packs: list[PackView],
        controller: str | None,
        controller_online: bool,
        controller_power: float | None,
        now: float,
    ) -> tuple[str | None, list[Command]]:
        """Begin. Returns why it cannot, or None and the commands to send."""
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
        self.pack, self.controller, self.started = highest.topic, controller, now
        self.result = None
        self._next("pausing", now)
        return None, [Command(controller, "PAUSE")]

    def sent(self, cmd: Command, now: float) -> None:
        """The engine tells when a command of this phase went out."""
        if not self.active or cmd.topic != self.controller:
            return
        expected = {"pausing": "PAUSE", "opening": "STOP", "closing": "RESUME"}.get(self.phase)
        if cmd.command == expected and self.sent_at is None:
            self.sent_at = now

    def abort(self, reason: str, packs: list[PackView], controller: str | None, now: float) -> list[Command]:
        """Back to normal: the controller RESUMEd (that clears both its pause and its equipment stop)."""
        target = self.controller or controller
        was_active = self.active
        self._finish(f"aborted: {reason}", now)
        return [Command(target, "RESUME")] if was_active and target else []

    def step(
        self, packs: list[PackView], controller: str | None, now: float, controller_online: bool = True
    ) -> tuple[list[str], list[Command]]:
        """One look at the situation. Returns messages and the commands to send."""
        if not self.active or self.phase_at is None:
            return [], []

        def stop(reason: str) -> tuple[list[str], list[Command]]:
            return [f"rejoin assist stopped: {reason}"], self.abort(reason, packs, controller, now)

        if any(p.faulted for p in packs):
            return stop("a pack reports a fault")
        if controller_online:
            self.controller_gone_since = None
        else:
            self.controller_gone_since = self.controller_gone_since or now
            if now - self.controller_gone_since >= CONTROLLER_GONE_S:
                return stop("the controller is offline")
        if self.sent_at is None:
            if now - self.phase_at > SEND_TIMEOUT_S:
                return stop("a command to the controller could not be sent")
            return [], []

        if self.phase == "pausing":
            if now - self.sent_at >= PAUSE_WAIT_S:
                self._next("opening", now)
                return ["controller paused: Open Contactors (STOP) on the controller"], [Command(self.controller, "STOP")]
            return [], []

        if self.phase == "opening":
            empty = all(abs(p.current or 0.0) < CARRY_A for p in packs if p.online)
            if empty and now - self.sent_at >= EMPTY_MIN_S:
                highest = max((p for p in packs if p.online and p.voltage is not None), key=lambda p: p.voltage or 0.0, default=None)
                self.pack = highest.topic if highest else self.pack
                self._next("closing", now)
                return [f"every contactor open: Resume charge/discharge (RESUME) on the controller, it closes {self.pack} first"], [Command(self.controller, "RESUME")]
            if now - self.sent_at > EMPTY_TIMEOUT_S:
                return stop("the packs still carried current 60 s after STOP")
            return [], []

        if self.phase == "closing":
            main = next((p for p in packs if p.topic == self.pack), None)
            if main is not None and main.online and abs(main.current or 0.0) >= CARRY_A:
                self._finish("done", now)
                return [f"{main.topic} is in as the main pack; the controller lets the others in by pre-join"], []
            if now - self.sent_at > MAIN_JOIN_S:
                # The controller is RESUMEd already; nothing else to undo
                self._finish("aborted: the highest pack was not in within 10 minutes", now)
                return ["rejoin assist stopped: the highest pack was not in within 10 minutes"], []
            return [], []
        return [], []
