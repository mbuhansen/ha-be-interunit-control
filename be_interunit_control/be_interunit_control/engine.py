"""The pilot: keeps the packs, works out the system figures, runs the balancing sessions and the rejoin assist.

Every command to an emulator goes through one queue, sent a few seconds apart, and every action is written to the
event log. With auto balancing off (the default) nothing is started on its own: the pilot only says what it would do.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from datetime import datetime, timedelta
from statistics import median
from typing import Any, Awaitable, Callable

from . import VERSION
from .balancing import Forecast, check_window, find_window, next_charge, parse_open_spot, parse_series, price_threshold
from .model import BMS_WAKE_HOLD_S, PackModel
from .pack import Pack
from .profiles import PROFILES
from .rejoin import CONTROLLER_GONE_S, DISCHARGE_W, Command, PackView, Rejoin, restore_all
from .settings import Settings
from .store import Store

_LOGGER = logging.getLogger(__name__)

COMMAND_GAP_S = 3.0  # between two commands
# The names of the emulator's buttons in Home Assistant, so the log matches them
BUTTON_NAMES = {
    "PAUSE": "Pause charge/discharge (PAUSE)",
    "RESUME": "Resume charge/discharge (RESUME)",
    "STOP": "Open Contactors (STOP)",
}
WAITING_S = 60.0  # a pack has to look left out this long before it counts as waiting
REJOIN_AUTO_AFTER_S = 600.0  # auto: start the rejoin assist when a pack has waited this long
CONFIRM_S = 300.0  # a pack told to balance must be asleep within this
STOP_RETRY_S = 300.0
HISTORY_EVERY_S = 60.0
HISTORY_KEPT = 48 * 60
EVENTS_KEPT = 200
SAVE_EVERY_S = 60.0
FORECAST_EVERY_S = 300.0
PLAN_EVERY_S = 60.0  # the balancing window is searched again this often (a week of half hours)
FORECAST_MAX_AGE_S = 1800.0  # an older forecast (the reads keep failing) is not planned or started on
COMPARE_EVERY_S = 60.0
STOP_IDLE_W = 150.0  # the inverter stopped at its maximum or minimum: the controller's power within this
STOP_HOLD_S = 120.0  # for this long
STOP_SOC_MARGIN = 0.5  # the controller's SoC (what the inverter sees) this close to the limit
FULL_NEAR_SOC = 5.0  # a pack that is not in (it balances) counts as full at a stop at the maximum, at most this far below it
FULL_HOLD_OUT_WH = 100.0  # discharged since that stop: no longer full
FULL_REOPEN_WH = 20.0  # charged since the last discharge: idle at the maximum is a stop there again
FULL_GAP_S = 60.0  # longer without the controller: something may have been discharged unseen
STOP_REARM_SOC = 2.0  # a new stop at the same limit counts once the SoC has been this far from it
STOP_RAISED_SOC = 2.0  # the inverter raises its own minimum a little (5 to 6 %): a stop this far above it counts too
JOIN_GAP_V = 1.5  # the emulator's own limit for letting a pack in
JOINED_GAP_V = 0.5  # this close to the packs on the DC bus, for WAITING_S, a pack without current is in too
ABOVE_S = 600.0  # a pack is above the others once it has been so this long: a load makes their voltage sag for a while
REJOIN_DISCHARGE_S = 900.0  # auto: the system has discharged this long, at least DISCHARGE_W on average
REJOIN_CHARGE_W = 150.0  # charging above this starts that time over
REJOIN_CHARGE_WITHIN = timedelta(hours=3)  # auto: a charge that starts within this is waited for, if the others last
REJOIN_CHARGE_KWH = 1.0  # a charge: Predbat's forecast of the stored energy rises more than this
SYSTEM_CURRENT_A = 3.0
START_HOLD_S = 120.0  # after a start the figures keep a pack that was in, until its first /info or this long
HOLD_MAX_OFF_S = 600.0  # but not when the add-on was stopped longer than this
DROPOUT_HOLD_S = 300.0  # a pack that goes offline is still counted in the shown figures this long (Predbat runs every 5 min)
ERROR_HOLD_S = 600.0  # and one that reports an error this long: an emulator update may give one for a while
OTHERS_MIN_KWH = 2.0  # one asleep, paused or waiting above the others is counted while they hold more than this above the minimum
OTHERS_LOW_S = 60.0  # for this long: right after an outage not every pack has been heard
PACK_IDLE_A = 0.3
START_STALE_S = 60.0  # a Start balancing that could not be sent within this is dropped
HELD_RETRY_S = 900.0  # a pack the pilot opened and let in again, still carrying nothing: RESUME again after this
HELD_TRIES = 12
AUTO_AGAIN_AFTER_S = 24 * 3600.0  # auto: a pack whose balancing just ended (or was stopped) waits this long
NEXT_CHARGE_W = 300.0  # balance at the next charge: charging is the controller above this
NEXT_IDLE_W = 150.0  # and it has stopped once it stays at or below this
NEXT_IDLE_S = 120.0  # for this long
TAPER_CHARGE_W = 300.0  # charging: the controller's power above this
TAPER_EVERY_S = 60.0  # one step down a minute
TAPER_DISCHARGE_S = 120.0  # discharging this long ends it
TAPER_FULL_SOC = 99.9  # the controller reports 100 %: it ends
REJOIN_COOLDOWN_S = 3 * 3600.0  # auto: no new rejoin assist this long after one failed

Publisher = Callable[[str, str], Awaitable[bool]]
Notifier = Callable[[str, str], Awaitable[None]]


class Engine:
    def __init__(self, store: Store, now: float | None = None) -> None:
        self.store = store
        state = store.load("state")
        self.settings = Settings.from_dict(state.get("settings"))
        self.packs: dict[str, Pack] = {}
        self.models: dict[str, PackModel] = {}
        for topic, cfg in (state.get("packs") or {}).items():
            self.packs[topic] = Pack(topic, cfg.get("name"), cfg.get("role", "pack"), cfg.get("controller"), cfg.get("profile"))
            self.packs[topic].role_manual = bool(cfg.get("role_manual"))
            self.packs[topic].auto_allowed = cfg.get("auto_allowed", True) is not False
            self.packs[topic].balance_next = bool(cfg.get("balance_next"))
        for topic, m in (state.get("models") or {}).items():
            self.models[topic] = PackModel(m)
        self.session: dict[str, Any] | None = state.get("session")
        # Packs out of reach, no longer counted in the shown figures until they carry current again: see system()
        self.released: set[str] = set(state.get("released") or [])
        self.rejoin = Rejoin(state.get("rejoin"))
        self.events: deque[dict[str, Any]] = deque(state.get("events") or [], maxlen=EVENTS_KEPT)
        history = store.load("history")
        self.history: dict[str, deque[list[Any]]] = {t: deque(v, maxlen=HISTORY_KEPT) for t, v in history.items()}
        self.history_at: dict[str, float] = {}
        self.waiting_since: dict[str, float] = {}
        self.on_bus: set[str] = set()  # carried current when it last could: in, also while nothing flows
        self.joined_since: dict[str, float] = {}  # without current, but at the voltage of the packs on the bus
        self.above_since: dict[str, float] = {}  # its voltage above that of the packs on the bus
        self.paused_since: dict[str, float] = {}
        self.errored: set[str] = set()  # not available since an error, also while its emulator restarts after it
        self.others_low_since: float | None = None
        self.discharge: deque[tuple[float, float]] = deque()  # (time, W) of the controller since it last charged
        self.rejoin_wait: dict[str, Any] | None = None  # why the automatic rejoin assist waits, for the page
        # When each pack was last online without an error, and the ones past the hold after that: _held_after_dropout
        self.last_ok: dict[str, float] = {
            k: float(v) for k, v in (state.get("last_ok") or {}).items() if isinstance(v, (int, float))
        }
        self.dropped: set[str] = set(state.get("dropped") or [])
        self.queue: deque[Command] = deque(
            Command(c["topic"], c["command"], c.get("payload", "PRESS"), c.get("at", 0.0))
            for c in state.get("queue") or []
            if isinstance(c, dict) and "topic" in c and "command" in c
        )
        # Emulators the pilot opened (STOP) or paused: {"at": when RESUME went out or None, "tries": n}
        self.held: dict[str, dict[str, Any]] = dict(state.get("held") or {})
        self.urgent = False  # save at the end of this tick
        self.session_ended: dict[str, float] = dict(state.get("session_ended") or {})
        # When each pack first came to watch / needed: its deadline is this + watch_within_days / needed_within_days
        self.watch_since: dict[str, float] = {
            k: float(v) for k, v in (state.get("watch_since") or {}).items() if isinstance(v, (int, float))
        }
        self.needed_since: dict[str, float] = {
            k: float(v) for k, v in (state.get("needed_since") or {}).items() if isinstance(v, (int, float))
        }
        # Charge taper: {"restore": W written back at the end, "limit": W now, "leader", "since", "step_at", ...}
        self.taper: dict[str, Any] = dict(state.get("taper") or {})
        self.charging_seen = False  # balance at the next charge: the system has charged since the last stop
        self.charge_idle_since: float | None = None
        if self.taper:
            self.taper["release"] = "the add-on restarted"  # nothing is known about the time between: give it back
        self.multi_sleep_said = False
        self.last_command_at = 0.0
        self.forecast: Forecast | None = None
        self.forecast_at = 0.0
        self.forecast_read_at = 0.0  # when the last good forecast was read
        self.forecast_serial = 0  # counts the forecasts read: part of the window cache's key
        self.forecast_error: str | None = None
        self.compare: dict[str, Any] | None = None
        self.compare_at = 0.0
        self.inverter: dict[str, Any] = {}  # the battery power read from Home Assistant
        self.inverter_at = 0.0
        # The inverter's stops at its maximum ("full") and minimum ("empty"): since when, and whether this one is taken
        self.stop_since: dict[str, float] = {}
        self.stop_low: dict[str, float] = {}  # the lowest SoC since the stop began: before it springs back up
        self.last_flow: str | None = None  # "charge" or "discharge": what the system did last before it went idle
        # The packs whose BMS-based energy is held at full while the inverter stays at its maximum (None: not there)
        hold = state.get("full_hold")
        self.full_hold: list[str] | None = list(hold) if isinstance(hold, list) else None
        out_wh = state.get("full_out_wh")
        self.full_out_wh = float(out_wh) if isinstance(out_wh, (int, float)) else 0.0  # discharged since the stop
        self.full_in_wh = 0.0  # charged since the last discharge
        self.full_late: set[str] = set()  # not available at the stop: looked at once they are
        self.full_said: set[str] = set()  # logged as counted as full while not in
        self.full_open = bool(state.get("full_open", True))  # not discharged since the last charge: idle there is a stop
        self.full_tick = 0.0
        self.full_since: float | None = None
        self.stop_done: dict[str, bool] = {k: bool(v) for k, v in (state.get("stop_done") or {}).items()}
        self.plan: dict[str, Any] | None = None
        self._window_cache: tuple[Any, float, Any, str] | None = None  # (inputs, when, window, reason)
        self.shadow_said: str | None = None
        self.saved_at = now or time.time()
        self.started_at = self.saved_at
        # The packs that were in when the state was saved: shown as in until they are heard, see _held_at_start
        was_in, was_at = state.get("online"), state.get("online_at")
        fresh = isinstance(was_at, (int, float)) and 0 <= self.started_at - was_at <= HOLD_MAX_OFF_S
        self.in_at_stop: set[str] = set(was_in) if fresh and isinstance(was_in, list) else set()
        # Of those, the ones on the bus: the controller sees only them
        self.on_bus_at_stop: set[str] = self.in_at_stop & set(state.get("on_bus", was_in) or [])
        self.on_bus |= self.on_bus_at_stop
        self.dirty = False
        self.publisher: Publisher | None = None
        self.notifier: Notifier | None = None
        self.ha_get: Callable[[str], Awaitable[dict[str, Any] | None]] | None = None
        self.ha_call: Callable[[str, str, dict[str, Any]], Awaitable[bool]] | None = None
        self.ha_service: Callable[[str, str, dict[str, Any]], Awaitable[dict[str, Any] | None]] | None = None
        self.mqtt_connected: Callable[[], bool] = lambda: False
        self.listeners: list[Callable[[], None]] = []
        self._pending_lwt: dict[str, str] = {}  # LWT heard before the emulator's first /info
        self._pending_notes: list[tuple[str, str]] = []
        self._tick_lock: asyncio.Lock | None = None
        if self.rejoin.active:
            # Stopped half way: the commands that were left may be lost. Let everything in again.
            start = now or time.time()
            self.rejoin.abort("the add-on restarted", [], None, start)
            self.queue = deque(c for c in self.queue if c.command not in ("STOP", "PAUSE", "STARTBALANCING"))
            self._queue_restore(start)
            self.log("the add-on restarted during the rejoin assist: letting every pack in again", None, "warning", start)

    # --- persistence -------------------------------------------------------------------------------------------

    def save(self, now: float | None = None) -> None:
        now = now or time.time()
        self.store.save(
            "state",
            {
                # The packs counted in the shown figures: kept through a restart until they are heard
                "online": [
                    p.topic
                    for p in self.pack_list()
                    if p.topic not in self.released
                    and (self._held_at_start(p, now) or self._available(p, now) or self._held_after_dropout(p, now))
                ],
                "on_bus": [
                    p.topic
                    for p in self.pack_list()
                    if (self._held_at_start(p, now) and p.topic in self.on_bus_at_stop) or self.status(p, now) == "online"
                ],
                "last_ok": self.last_ok,
                "dropped": sorted(self.dropped),
                "online_at": now,
                "settings": self.settings.to_dict(),
                "packs": {
                    t: {
                        "name": p.name,
                        "role": p.role,
                        "controller": p.controller,
                        "role_manual": p.role_manual,
                        "profile": p.profile_key,
                        "auto_allowed": p.auto_allowed,
                        "balance_next": p.balance_next,
                    }
                    for t, p in self.packs.items()
                },
                "models": {t: m.to_dict() for t, m in self.models.items()},
                "session": self.session,
                "rejoin": self.rejoin.to_dict(),
                "events": list(self.events),
                "queue": [c.to_dict() for c in self.queue],
                "held": self.held,
                "session_ended": self.session_ended,
                "released": sorted(self.released),
                "watch_since": self.watch_since,
                "needed_since": self.needed_since,
                "taper": self.taper,
                "stop_done": self.stop_done,
                "full_hold": self.full_hold,
                "full_out_wh": round(self.full_out_wh, 1),
                "full_open": self.full_open,
            },
        )
        self.store.save("history", {t: list(v) for t, v in self.history.items()})
        self.dirty = False
        self.urgent = False

    def log(self, message: str, pack: str | None = None, level: str = "info", now: float | None = None) -> None:
        entry = {"t": now or time.time(), "pack": pack, "level": level, "message": message}
        self.events.append(entry)
        self.dirty = True
        (_LOGGER.warning if level == "warning" else _LOGGER.info)("%s%s", f"[{pack}] " if pack else "", message)

    # --- MQTT input --------------------------------------------------------------------------------------------

    def on_mqtt(self, topic: str, payload: bytes, now: float | None = None) -> None:
        now = now or time.time()
        if "/" not in topic:
            return
        host, sub = topic.rsplit("/", 1)
        text = payload.decode("utf-8", errors="replace")
        if sub == "status":
            if host in self.packs:
                before = self.packs[host].lwt
                self.packs[host].update_status(text)
                if before != self.packs[host].lwt and self.packs[host].role != "ignore":
                    self.log(f"emulator {self.packs[host].lwt}", self.packs[host].name, "warning" if self.packs[host].lwt == "offline" else "info", now)
            else:
                self._pending_lwt[host] = text
            return
        if sub not in ("info", "info_multi", "events", "spec_data"):
            return
        try:
            data = json.loads(text) if text else None
        except ValueError:
            return
        if not isinstance(data, dict):
            return
        if sub == "spec_data":
            pack = self.packs.get(host)
            if pack is not None and pack.role == "pack":
                pack.update_cells(data, now)
            return
        if sub == "events":
            if host in self.packs and self.packs[host].role != "ignore":
                msg = data.get("message") or data.get("event_type")
                if msg:
                    self.log(f"emulator event: {data.get('event_type', '')} {data.get('message', '')}".strip(), self.packs[host].name, "info", now)
            return
        pack = self.packs.get(host)
        if pack is None:
            if sub == "info" and not ({"bms_status", "emulator_status", "SOC_real"} & data.keys()):
                return  # not a Battery-Emulator
            pack = self._add(host, data, sub == "info_multi", now)
        if sub == "info_multi":
            pack.has_multi = True
            if pack.role == "pack" and not pack.role_manual:
                pack.role = "controller"
                pack.controller = None
                self.models.pop(host, None)
                # Its rows as a pack hold the real SoC, not the scaled one the inverter sees: start its history anew
                self.history.pop(host, None)
                self.history_at.pop(host, None)
                self.waiting_since.pop(host, None)
                for other in self.packs.values():
                    if other.role == "pack" and other.controller is None:
                        other.controller = host
                self.log(f"{host} publishes /info_multi: it is the controller", None, "info", now)
                self.dirty = True
            return
        pack.update_info(data, now)
        if pack.role == "controller":
            self._sample_history(pack, None, now)
        if pack.role == "pack":
            model = self.models.setdefault(host, PackModel())
            for message in model.step(pack, now, self.settings):
                self.log(message, pack.name, "info", now)
            model.note_delta_after()
            self._sample_history(pack, model, now)
            self.dirty = True

    def _add(self, host: str, data: dict[str, Any], multi: bool, now: float) -> Pack:
        total = data.get("total_capacity")
        is_controller = multi or (isinstance(total, (int, float)) and total > 30000)
        role = "controller" if is_controller else "pack"
        controllers = [p.topic for p in self.packs.values() if p.role == "controller"]
        pack = Pack(host, None, role, None if is_controller or len(controllers) != 1 else controllers[0])
        if host in self._pending_lwt:
            pack.update_status(self._pending_lwt.pop(host))
        self.packs[host] = pack
        if is_controller:
            for other in self.packs.values():
                if other.role == "pack" and other.controller is None:
                    other.controller = host
        self.log(f"found emulator {host} ({role})", None, "info", now)
        self.dirty = True
        return pack

    def _sample_history(self, pack: Pack, model: PackModel | None, now: float) -> None:
        """One row a minute. The controller (model None) only gets its SoC: what the inverter sees, to set next to
        the packs' own SoC when looking for the one it follows in a jump."""
        if now - self.history_at.get(pack.topic, 0.0) < HISTORY_EVERY_S:
            return
        self.history_at[pack.topic] = now
        if model is None:
            soc = pack.get("SOC") if pack.get("SOC") is not None else pack.soc  # SOC: the scaled one the inverter sees
            row: list[Any] = [round(now), None, None, None, soc, 0, None]
            self.history.setdefault(pack.topic, deque(maxlen=HISTORY_KEPT)).append(row)
            return
        asleep = pack.sleeping
        valid = pack.cells_valid and not asleep
        row = [
            round(now),
            pack.cell_min_v if valid else None,
            pack.cell_max_v if valid else None,
            pack.delta_mv if valid else None,
            pack.soc if not asleep else None,
            1 if asleep else 0,
            round(self.energy_kwh(pack), 3) if model.energy_wh is not None else None,
        ]
        self.history.setdefault(pack.topic, deque(maxlen=HISTORY_KEPT)).append(row)

    # --- figures -----------------------------------------------------------------------------------------------

    def pack_list(self) -> list[Pack]:
        return [p for p in self.packs.values() if p.role == "pack"]

    def controller_of(self, pack: Pack | None = None) -> Pack | None:
        if pack is not None and pack.controller in self.packs:
            return self.packs[pack.controller]
        controllers = [p for p in self.packs.values() if p.role == "controller"]
        return controllers[0] if len(controllers) == 1 else None

    def status(self, pack: Pack, now: float) -> str:
        """offline / balancing / fault / paused / waiting_to_reconnect / online. Only 'online' counts as in."""
        if not pack.online(now):
            return "offline"
        if pack.sleeping:
            return "balancing"
        if pack.faulted:
            return "fault"
        if pack.paused:
            return "paused"
        if self.waiting_since.get(pack.topic) is not None and now - self.waiting_since[pack.topic] >= WAITING_S:
            return "waiting_to_reconnect"
        return "online"

    def voltage_gap(self, pack: Pack, now: float) -> float | None:
        """To the packs that carry current: they are on the DC bus. While none does, to those that did last, else to
        all the others."""
        others = [
            p
            for p in self.pack_list()
            if p.topic != pack.topic and p.voltage is not None and p.online(now) and not p.sleeping and not p.paused
        ]
        bus = [p for p in others if self._carries(p)] or [p for p in others if p.topic in self.on_bus]
        volts = [p.voltage for p in bus or [p for p in others if not p.faulted]]
        if pack.voltage is None or not volts:
            return None
        return round(pack.voltage - median(volts), 2)

    @staticmethod
    def _carries(pack: Pack) -> bool:
        return abs(pack.current or 0.0) >= PACK_IDLE_A

    def _waiting(self, now: float) -> list[str]:
        """Packs that have looked left out long enough to count as waiting to reconnect."""
        return [t for t, since in self.waiting_since.items() if t in self.packs and now - since >= WAITING_S]

    def _update_waiting(self, now: float) -> None:
        """A pack is left out when the others carry current and it does not, or its voltage is too far off. Once it
        counts as waiting it stays so until it carries current itself, or has the voltage of the packs on the bus for a
        while: a small or varying load proves nothing."""
        for pack in self.pack_list():
            self._mark_ok(pack, now)
            topic = pack.topic
            if pack.paused:
                self.paused_since.setdefault(topic, now)
            else:
                self.paused_since.pop(topic, None)
            if not pack.online(now) or pack.sleeping or pack.paused or pack.faulted:
                for since in (self.waiting_since, self.joined_since, self.above_since):
                    since.pop(topic, None)
                self.on_bus.discard(topic)
                continue
            gap = self.voltage_gap(pack, now)
            if gap is not None and gap > JOIN_GAP_V:
                self.above_since.setdefault(topic, now)
            else:
                self.above_since.pop(topic, None)
            if self._carries(pack):
                self._mark_in(topic)
                continue
            others = [p for p in self.pack_list() if p.topic != topic and p.online(now) and not p.sleeping and not p.paused]
            others_current = sum(abs(p.current or 0.0) for p in others)
            if gap is not None and abs(gap) <= JOINED_GAP_V and others_current <= SYSTEM_CURRENT_A:
                if now - self.joined_since.setdefault(topic, now) >= WAITING_S:
                    self._mark_in(topic)
                    continue
            else:
                self.joined_since.pop(topic, None)
            if self.status(pack, now) == "waiting_to_reconnect":
                self.on_bus.discard(topic)
                continue
            # At rest the voltage says nothing about a pack that was in: the ones that wait may be far below it
            loaded = any(self._carries(p) for p in others)
            off = gap is not None and abs(gap) > JOIN_GAP_V and (loaded or topic not in self.on_bus)
            if others_current > SYSTEM_CURRENT_A or off:
                self.waiting_since.setdefault(topic, now)
            else:
                self.waiting_since.pop(topic, None)

    def _mark_in(self, topic: str) -> None:
        self.on_bus.add(topic)
        self.waiting_since.pop(topic, None)
        if topic in self.released:
            self.released.discard(topic)
            self.dirty = True

    def _above(self, pack: Pack, now: float) -> bool:
        since = self.above_since.get(pack.topic)
        return since is not None and now - since >= ABOVE_S

    @staticmethod
    def _available(pack: Pack, now: float) -> bool:
        """Its energy is there, in or not: only a pack that is offline, reports an error or has no battery to read
        (its emulator just started, or the battery does not answer) is really out."""
        return pack.online(now) and not pack.faulted and (pack.sleeping or (pack.voltage is not None and pack.soc is not None))

    def _mark_ok(self, pack: Pack, now: float) -> bool:
        """Note when a pack is available: the shown figures keep it for a while from then."""
        if self._available(pack, now):
            self.last_ok[pack.topic] = now
            self.dropped.discard(pack.topic)
            self.errored.discard(pack.topic)
            return True
        if pack.faulted:
            self.errored.add(pack.topic)
        return False

    def capacity_kwh(self, pack: Pack) -> tuple[float, str]:
        """On Predbat's scale: 0 to 100 %, with the inverter's usual minimum at its share (5 %)."""
        model = self.models.get(pack.topic) or PackModel()
        wh, source = model.capacity(pack, base=self.settings.inverter_min_soc, factor=self.settings.scale_factor)
        return wh / 1000.0, source

    def energy_kwh(self, pack: Pack) -> float | None:
        """On Predbat's scale: the energy counted above the inverter's minimum plus the share below it."""
        model = self.models.get(pack.topic)
        if model is None or model.energy_wh is None:
            return None
        cap, _ = self.capacity_kwh(pack)
        return min(cap, model.energy_wh / 1000.0 + cap * self.settings.inverter_min_soc / 100.0)

    def bms_smooth_kwh(self, pack: Pack) -> float | None:
        """On Predbat's scale: the smoothed BMS-based energy above the inverter's minimum plus the share below it."""
        model = self.models.get(pack.topic)
        if model is None or model.bms_wh is None:
            return None
        cap, _ = self.capacity_kwh(pack)
        return min(cap, model.bms_wh / 1000.0 + cap * self.settings.inverter_min_soc / 100.0)

    def predbat_kwh(self, pack: Pack) -> float:
        """The BMS-based energy, or the counted one until its BMS has been heard."""
        smooth = self.bms_smooth_kwh(pack)
        return smooth if smooth is not None else self.energy_kwh(pack) or 0.0

    def remaining_usable_kwh(self, wh: float, cap: float) -> float:
        """For comparison: the remaining energy a BMS (or the controller, the sum of them) reports, above the inverter's
        minimum. It is counted from the packs' real 0 %, which the controller's scaling may put near that minimum.
        cap: the capacity it belongs to, on Predbat's scale."""
        low = self.settings.controller_min_soc
        return max(0.0, wh / 1000.0 - cap * low / (100.0 - low) - cap * self.settings.inverter_min_soc / 100.0)

    def bms_energy_kwh(self, pack: Pack) -> float | None:
        """For comparison only: the BMS's own figure, its SoC brought to the inverter's scale, times the capacity."""
        soc = pack.get("SOC") if pack.get("SOC") is not None else pack.soc
        if soc is None:
            return None
        cap, _ = self.capacity_kwh(pack)
        return cap * self.settings.scaled_soc(soc) / 100.0

    def _held_at_start(self, pack: Pack, now: float) -> bool:
        """Just started and not heard from yet, but in when the add-on stopped: still counted in the shown figures."""
        return (
            pack.topic in self.in_at_stop
            and pack.last_seen == 0
            and pack.lwt != "offline"
            and 0 <= now - self.started_at < START_HOLD_S
        )

    def _held_after_dropout(self, pack: Pack, now: float) -> bool:
        """Offline (or not heard) or with an error only since a moment ago: still counted in the shown figures for
        DROPOUT_HOLD_S or ERROR_HOLD_S, so an emulator update or a short gap does not reach Predbat. Once past it,
        it stays out until it is available again."""
        last = self.last_ok.get(pack.topic)
        if last is None or pack.topic in self.dropped or self._available(pack, now):
            return False
        if 0 <= now - last < (ERROR_HOLD_S if pack.topic in self.errored else DROPOUT_HOLD_S):
            return True
        self.dropped.add(pack.topic)
        return False

    def _out_of_reach(self, pack: Pack, now: float) -> bool:
        """Asleep, paused or waiting above the others: the inverter stops at their minimum before it gets to this
        energy. A pack waiting below them comes in as they are discharged."""
        if pack.sleeping:
            return True
        if pack.paused:  # not for a short pause
            return now - self.paused_since.get(pack.topic, now) >= DROPOUT_HOLD_S
        return self.status(pack, now) == "waiting_to_reconnect" and self._above(pack, now)

    def system(self, now: float, shown: bool = False) -> dict[str, Any]:
        """shown: for the page and Home Assistant. Right after a start the packs that were in are counted until they
        are heard, and with no pack in the figures are None (unknown), never 0: Predbat would take it as an empty
        battery. There a pack is counted as long as it is available, also while it balances or waits to come in, and
        for a moment after it is not (packs_held), with the energy it had. The decisions use the plain figures: only
        packs that are in, and 0 without any."""
        packs = self.pack_list()
        base = self.settings.inverter_min_soc
        total_kwh = 0.0
        # What is really in: the controller only sees these, and the decisions depend on them
        in_kwh = in_stored = in_bms = 0.0
        counted: list[Pack] = []
        pending: list[Pack] = []
        for pack in packs:
            total_kwh += self.capacity_kwh(pack)[0]
            available = self._mark_ok(pack, now)
            # Awake or just heard, a pack looks in for a minute: not in the shown figures if it was out of reach
            not_yet = shown and (not available or (pack.topic in self.released and not self._carries(pack)))
            if self.status(pack, now) == "online" and not not_yet:
                counted.append(pack)
                in_kwh += self.capacity_kwh(pack)[0]
                in_stored += self.energy_kwh(pack) or 0.0
                in_bms += self.predbat_kwh(pack)
            elif shown:
                pending.append(pack)
        held: list[str] = []
        # The others: all that is counted but the packs out of reach, which depend on them. A pack held at start is
        # physically in, so the controller sees it
        others_kwh, others_stored = in_kwh, in_stored
        distant: list[Pack] = []
        for pack in pending:
            start = self._held_at_start(pack, now)
            if not (start or self._available(pack, now) or self._held_after_dropout(pack, now)):
                continue
            if not start and (pack.topic in self.released or self._out_of_reach(pack, now)):
                distant.append(pack)
                continue
            counted.append(pack)
            cap, energy = self.capacity_kwh(pack)[0], self.energy_kwh(pack) or 0.0
            others_kwh += cap
            others_stored += energy
            if start and pack.topic in self.on_bus_at_stop:
                in_kwh += cap
                in_stored += energy
                in_bms += self.predbat_kwh(pack)
            else:
                held.append(pack.name)
        others_heard = bool(counted)
        low = others_heard and others_stored - others_kwh * base / 100.0 <= OTHERS_MIN_KWH
        if shown:
            self.others_low_since = (self.others_low_since or now) if low and distant else None
        for pack in distant:
            if not others_heard:  # nothing to weigh it against, as when it is the first one heard after an outage
                if pack.topic not in self.released:
                    counted.append(pack)
                    held.append(pack.name)
                continue
            if pack.topic in self.released:
                continue
            if not low or now - (self.others_low_since or now) < OTHERS_LOW_S:
                counted.append(pack)
                held.append(pack.name)
            else:
                # Until it carries current again: back and forth around the limit would reach Predbat
                self.released.add(pack.topic)
                self.dirty = True
                self.log("the other packs are nearly empty: this pack is out of reach and no longer counted", pack.name, "info", now)
        online_kwh = stored_kwh = bms_kwh = stored_bms_kwh = 0.0
        bms_complete = True
        for pack in counted:
            online_kwh += self.capacity_kwh(pack)[0]
            energy = self.energy_kwh(pack)
            if energy is not None:
                stored_kwh += energy
            stored_bms_kwh += self.predbat_kwh(pack)
            bms = self.bms_energy_kwh(pack)
            if bms is None:
                bms_complete = False
            else:
                bms_kwh += bms
        out = [p.name for p in packs if p not in counted]
        controller = self.controller_of()
        ctrl_wh = controller.remaining_wh if controller is not None and controller.online(now) else None
        # The controller adds up the packs whose contactors are closed. A paused pack may have them open or closed, which
        # it does not tell, so there is nothing to compare with then
        paused = any(self.status(p, now) == "paused" for p in packs)
        ctrl_usable = self.remaining_usable_kwh(ctrl_wh, in_kwh) if ctrl_wh is not None and in_kwh and not paused else None
        in_usable = max(0.0, in_bms - in_kwh * base / 100.0)
        if ctrl_wh is not None and self.settings.controller_min_soc:
            # It is above the real 0 %: add what lies between that and the controller's 0 % (or take it off)
            ctrl_wh -= in_kwh * 1000.0 * self.settings.controller_min_soc / (100.0 - self.settings.controller_min_soc)
        share = 1.0 - self.settings.inverter_min_soc / 100.0
        reserve = online_kwh * self.settings.inverter_min_soc / 100.0
        known = bool(online_kwh) or not shown
        return {
            # Predbat's scale: soc_kw and soc_max, with its reserve at the inverter's minimum
            "stored_kwh": round(stored_kwh, 2) if known else None,
            "stored_soc": round(stored_kwh / online_kwh * 100.0, 1) if online_kwh else None,
            "capacity_online_kwh": round(online_kwh, 2) if known else None,
            "capacity_total_kwh": round(total_kwh, 2),
            "capacity_missing_kwh": round(total_kwh - online_kwh, 2),
            "packs_out": out,
            "packs_held": held,  # out right now, but still counted: it balances, waits to come in or just dropped out
            "reserve_kwh": round(reserve, 2) if known else None,  # where the inverter stops: Predbat's reserve
            # What can be taken out above the inverter's minimum
            "usable_online_kwh": round(online_kwh * share, 2) if known else None,
            "stored_usable_kwh": round(max(0.0, stored_kwh - reserve), 2) if known else None,
            # The same from the BMS, smoothed (for now, while the count drifts): on the same scale
            "stored_bms_kwh": round(stored_bms_kwh, 2) if known else None,
            "stored_bms_soc": round(stored_bms_kwh / online_kwh * 100.0, 1) if online_kwh else None,
            "stored_bms_usable_kwh": round(max(0.0, stored_bms_kwh - reserve), 2) if known else None,
            "stored_bms_diff_kwh": round(stored_bms_kwh - stored_kwh, 2) if known else None,
            # For the page: what the controller says is left above the minimum, and how far the BMS-based figure of the
            # packs that are in (the controller sees only them) is from it
            "controller_usable_kwh": round(ctrl_usable, 2) if ctrl_usable is not None else None,
            "stored_bms_controller_diff_kwh": round(in_usable - ctrl_usable, 2) if ctrl_usable is not None else None,
            # The check against the BMS: its SoC times the capacity, and the controller's own remaining energy
            "bms_kwh": round(bms_kwh, 2) if bms_complete and online_kwh else None,
            "bms_diff_kwh": round(stored_kwh - bms_kwh, 2) if bms_complete and online_kwh else None,
            "controller_kwh": round(ctrl_wh / 1000.0, 2) if ctrl_wh is not None and known else None,
            # Against what is really in: the controller does not see a pack that is held
            "controller_diff_kwh": round(in_stored - ctrl_wh / 1000.0, 2) if ctrl_wh is not None and known else None,
            "packs_power_w": round(sum((p.power or 0.0) for p in packs if self.status(p, now) == "online"), 1),
            "inverter_power_w": self.inverter.get("power_w"),
            "inverter_min_soc": self.min_soc(),
            "inverter_max_soc": self.max_soc(),
            "controller": controller.to_dict(now) if controller else None,
        }

    # --- the periodic work -------------------------------------------------------------------------------------

    async def tick(self, now: float | None = None) -> None:
        if self._tick_lock is None:
            self._tick_lock = asyncio.Lock()
        async with self._tick_lock:  # the loop and a button press may both tick
            await self._tick(now or time.time())

    async def _tick(self, now: float) -> None:
        # Each step on its own: a bad forecast must never keep the rejoin, the queue or the save from running
        for name, step in (
            ("waiting", self._update_waiting),
            ("forecast", self._refresh_forecast),
            ("compare", self._refresh_compare),
            ("inverter", self._refresh_inverter),
            ("stops", self._check_stops),
            ("session", self._run_session),
            ("plan", self._run_plan),
            ("rejoin", self._run_rejoin),
            ("next_charge", self._run_balance_next),
            ("taper", self._run_taper),
            ("held", self._check_held),
            ("queue", self._send_queue),
        ):
            try:
                result = step(now)
                if asyncio.iscoroutine(result):
                    await result
            except Exception:  # noqa: BLE001 - logged, and the other steps still run
                _LOGGER.exception("tick step %s failed", name)
        if self.dirty and (self.urgent or now - self.saved_at >= SAVE_EVERY_S):
            try:
                self.save(now)
            except OSError:
                _LOGGER.exception("could not save the state")
            self.saved_at = now
        for listener in list(self.listeners):
            listener()

    async def _refresh_forecast(self, now: float) -> None:
        if self.ha_get is None or now - self.forecast_at < FORECAST_EVERY_S:
            return
        self.forecast_at = now
        soc = await self.ha_get(self.settings.predbat_soc_entity)
        if not soc:
            self.forecast_error = "Predbat's forecast of the stored energy could not be read"
            return  # keep the last good one
        rates, rates_until, source, note = await self._read_prices()
        if not rates:
            self.forecast_error = note or "no prices could be read"
            return
        attrs = soc.get("attributes") or {}
        soc_series = parse_series(attrs.get("results"))
        if not soc_series:
            # Without it every window would only be provisional: say so instead of planning quietly on prices alone
            self.forecast_error = "Predbat's forecast of the stored energy is empty"
            return
        soc_max = attrs.get("soc_max")
        self.forecast = Forecast(
            rates,
            soc_series,
            float(soc_max) if isinstance(soc_max, (int, float)) and soc_max > 0 else None,
            rates_until,
            source,
        )
        self.forecast_read_at = now
        self.forecast_serial += 1
        self.forecast_error = note  # a fallback to Predbat's rates is shown, not hidden

    def _fresh_forecast(self, now: float) -> Forecast | None:
        """The forecast, unless the last good one is too old to plan or check a start on."""
        if self.forecast is None or now - self.forecast_read_at > FORECAST_MAX_AGE_S:
            return None
        return self.forecast

    async def _read_prices(self) -> tuple[list[tuple[datetime, float]], datetime | None, str, str | None]:
        """The 7-day prices from the price service (Open Spot Forecast), else Predbat's rates.
        Returns the prices (øre/kWh), the end of the last slot, the source and a note when the fallback was used."""
        note = None
        service = self.settings.price_service.strip()
        if service:
            domain, _, name = service.partition(".")
            response = None
            if self.ha_service is not None and domain and name:
                # Hourly means: the windows are checked each half hour, quarter prices would be sampled, not averaged
                data: dict[str, Any] = {"include_known": True, "hourly": True}
                if self.settings.price_entry_id.strip():
                    data["config_entry_id"] = self.settings.price_entry_id.strip()
                response = await self.ha_service(domain, name, data)
            rates, until = parse_open_spot(response)
            if len(rates) >= 8:
                return rates, until, service, None
            if response and response.get("forecast") and not rates:
                note = f"{service} gives prices in {response.get('unit')}, only øre or kroner per kWh are used: using Predbat's rates"
            else:
                note = f"{service} gave no prices, using Predbat's rates"
        state = await self.ha_get(self.settings.predbat_rates_entity) if self.ha_get else None
        if not state:
            return [], None, "predbat", (note + " - which could not be read either") if note else "Predbat's rates could not be read"
        return parse_series((state.get("attributes") or {}).get("results")), None, "predbat", note

    async def _refresh_compare(self, now: float) -> None:
        if self.ha_get is None or not self.settings.compare_entity or now - self.compare_at < COMPARE_EVERY_S:
            return
        self.compare_at = now
        state = await self.ha_get(self.settings.compare_entity)
        if state:
            self.compare = {
                "entity": self.settings.compare_entity,
                "state": state.get("state"),
                "unit": (state.get("attributes") or {}).get("unit_of_measurement"),
            }

    async def _refresh_inverter(self, now: float) -> None:
        if self.ha_get is None or now - self.inverter_at < COMPARE_EVERY_S:
            return
        self.inverter_at = now
        out: dict[str, Any] = {}
        for key, entity in (("power_w", self.settings.inverter_power_entity),):
            if not entity:
                continue
            state = await self.ha_get(entity)
            try:
                out[key] = float(state["state"]) if state else None
            except (KeyError, TypeError, ValueError):
                out[key] = None
        if out.get("power_w") is not None:
            out["power_w"] = round(out["power_w"] * self.settings.inverter_power_factor, 1)
        self.inverter = out

    def min_soc(self) -> float:
        """The inverter's own minimum. Fixed: a minimum raised to hold the battery (or in the cold) must never count
        as a stop at the minimum. Only one the inverter raised a little itself (STOP_RAISED_SOC) does, and then the
        SoC it stopped at gives the energy above this minimum."""
        return self.settings.inverter_min_soc

    def max_soc(self) -> float:
        """The inverter's own maximum. Fixed, as the minimum."""
        return self.settings.inverter_max_soc

    def _check_stops(self, now: float) -> None:
        """The inverter stopped at its maximum or minimum SoC: every pack that is in is set to full or to its minimum.
        They follow the same voltage, so one pack at the limit means all of them are there."""
        controller = self.controller_of()
        if controller is None or not controller.online(now):
            self.stop_since.clear()
            self.full_since = None
            for model in self.models.values():
                model.bms_held = False
            return
        soc = controller.get("SOC")  # the SoC the inverter sees
        power = controller.power
        if soc is None or power is None:
            return
        idle = abs(power) < STOP_IDLE_W
        if not idle:
            self.last_flow = "charge" if power > 0 else "discharge"
        limits = {"full": self.max_soc(), "empty": self.min_soc()}
        stopped_full = False
        for kind, limit in limits.items():
            if kind == "full":
                at_limit = soc >= limit - STOP_SOC_MARGIN
            else:
                # The inverter may raise its own minimum a little (5 to 6 %), and the SoC springs back up a step once
                # the load is off: a stop after discharging, this close to the minimum, is at the minimum too
                at_limit = soc <= limit + STOP_SOC_MARGIN or (
                    self.last_flow == "discharge" and soc <= limit + STOP_RAISED_SOC + STOP_SOC_MARGIN)
            away = soc < limit - STOP_REARM_SOC if kind == "full" else soc > limit + STOP_RAISED_SOC + STOP_REARM_SOC
            if away and self.stop_done.get(kind):
                self.stop_done[kind] = False
                self.dirty = True
            if not (at_limit and idle) or self.stop_done.get(kind):
                self.stop_since.pop(kind, None)
                self.stop_low.pop(kind, None)
                continue
            since = self.stop_since.setdefault(kind, now)
            self.stop_low[kind] = min(self.stop_low.get(kind, soc), soc)
            if now - since < STOP_HOLD_S:
                continue
            low = self.stop_low.pop(kind, soc)
            if kind == "empty" and low > limit + STOP_RAISED_SOC:
                self.stop_since.pop(kind, None)  # it never came within the raised minimum: not a stop there
                continue
            self.stop_done[kind] = True
            stopped_full = stopped_full or kind == "full"
            self.stop_since.pop(kind, None)
            stop_soc = low if kind == "empty" and low > limit + STOP_SOC_MARGIN else None
            word = "maximum" if kind == "full" else "minimum"
            total_before = total_after = 0.0
            counted = False
            for pack in self.pack_list():
                if self.status(pack, now) != "online":
                    continue
                model = self.models.setdefault(pack.topic, PackModel())
                before = self.energy_kwh(pack)
                bms_before = model.bms_wh
                messages = (model.set_full(pack, now, self.settings) if kind == "full"
                            else model.set_empty(pack, now, self.settings, stop_soc))
                if kind == "full" and not self._counts_as_full(pack, limit, now):
                    model.bms_wh = bms_before  # just awake and far below the others: it only looks in
                for message in messages:
                    self.log(message, pack.name, "info", now)
                after = self.energy_kwh(pack)
                if before is not None and after is not None:
                    # What the count said just before the stop: the error it had, now set right
                    self.log(f"at the inverter's {word}: the energy was {before:.2f} kWh, now {after:.2f} kWh "
                             f"({before - after:+.2f} kWh)", pack.name, "info", now)
                    total_before += before
                    total_after += after
                    counted = True
            off = (f": the stored energy of the packs in was {total_before:.2f} kWh, now {total_after:.2f} kWh "
                   f"({total_before - total_after:+.2f} kWh)") if counted else ""
            raised = f", raised: stopped at {stop_soc:.1f} %" if stop_soc is not None else ""
            self.log(f"the inverter stopped at its {word} SoC ({limit:.0f} %{raised}){off}", None, "info", now)
            self.dirty = self.urgent = True
        self._hold_full(soc, power, stopped_full, now)

    def _hold_full(self, soc: float, power: float, stopped: bool, now: float) -> None:
        """While the inverter is stopped at its maximum, the BMS-based energy is the capacity: Predbat must see 100 %.
        A BMS that shows 99.5 % does not pull it down, and a pack that is not in counts as full too if its SoC is near
        full. It ends once FULL_HOLD_OUT_WH has been discharged (one short load is no reason to leave 100 %); from
        there each pack is pulled toward its BMS as usual. stopped: a new stop at the maximum was just taken."""
        limit = self.max_soc()
        dt = min(max(0.0, now - self.full_tick), FULL_GAP_S) if self.full_tick else 0.0
        gap = not self.full_tick or now - self.full_tick > FULL_GAP_S  # a restart or the controller was away
        self.full_tick = now
        discharging = power <= -STOP_IDLE_W
        if discharging:
            self.full_out_wh += -power * dt / 3600.0
            self.full_in_wh = 0.0
            if self.full_hold is None:
                self.full_open = False  # idle after a discharge is no stop at the maximum
        if self.full_hold is not None and (
            self.full_out_wh >= FULL_HOLD_OUT_WH
            or soc < limit - STOP_REARM_SOC
            or (gap and soc < limit - STOP_SOC_MARGIN)  # discharged while nobody looked
        ):
            self.full_hold = None
            self.full_open = False
            self.dirty = True
        if power >= STOP_IDLE_W:
            self.full_in_wh += power * dt / 3600.0
            if self.full_in_wh >= FULL_REOPEN_WH:
                self.full_open = True  # the next stop at the maximum is a new one
        if soc < limit - STOP_SOC_MARGIN or abs(power) >= STOP_IDLE_W:
            self.full_since = None
        elif self.full_since is None:
            self.full_since = now
        if stopped or (self.full_open and self.full_since is not None and now - self.full_since >= STOP_HOLD_S):
            self.full_open = False
            self.full_out_wh = self.full_in_wh = 0.0
            self.full_hold = []
            self.full_late = {p.topic for p in self.pack_list()}
            self.dirty = True
        for pack in self.pack_list():
            topic = pack.topic
            model = self.models.setdefault(topic, PackModel())
            status = self.status(pack, now)
            if status == "online":
                self.full_said.discard(topic)
            if self.full_hold is not None and not discharging and self._available(pack, now) and pack.soc is not None:
                full = self._counts_as_full(pack, limit, now)
                if topic in self.full_late:
                    self.full_late.discard(topic)
                    if full and topic not in self.full_hold:
                        self.full_hold.append(topic)
                        if status != "online" and topic not in self.full_said:
                            self.full_said.add(topic)
                            self.log("not in, but near full while the inverter is at its maximum: counted as full in "
                                     "the BMS-based energy", pack.name, "info", now)
                elif (topic in self.full_hold and not full and not pack.sleeping
                        and (model.awake_since is None or now - model.awake_since >= BMS_WAKE_HOLD_S)):
                    self.full_hold.remove(topic)  # awake, not in and lower than it seemed asleep
            model.bms_held = self.full_hold is not None and topic in self.full_hold and not discharging
            if model.bms_held:
                model.set_bms_full(pack, now, self.settings)
                self.dirty = True

    def _counts_as_full(self, pack: Pack, limit: float, now: float) -> bool:
        """At a stop at the maximum: the packs on the DC bus, and of the others those near full."""
        if not self._available(pack, now):
            return False
        if (self.status(pack, now) == "online" and pack.topic not in self.waiting_since
                and (pack.topic in self.on_bus or not self.on_bus)):
            return True
        soc = pack.get("SOC") if pack.get("SOC") is not None else pack.soc
        return soc is not None and self.settings.scaled_soc(soc) >= limit - FULL_NEAR_SOC

    # --- charge taper ------------------------------------------------------------------------------------------

    async def _write_charge_rate(self, watts: float) -> bool:
        if self.ha_call is None or not self.settings.charge_rate_entity:
            return False
        return await self.ha_call("number", "set_value", {"entity_id": self.settings.charge_rate_entity, "value": round(watts)})

    def _taper_leader(self, now: float) -> tuple[Pack, float] | None:
        """The pack ahead of the others: the highest SoC, its highest cell near full, its SoC well above the lowest."""
        packs = [p for p in self.pack_list() if self.status(p, now) == "online" and p.cells_valid and p.soc is not None]
        if len(packs) < 2:
            return None
        leader = max(packs, key=lambda p: p.soc or 0.0)
        lead = (leader.soc or 0.0) - min(p.soc or 0.0 for p in packs)
        if (leader.cell_max_v or 0.0) >= self.settings.taper_cell_v and lead >= self.settings.taper_lead_pct:
            return leader, lead
        return None

    def _pack_at_cell_limit(self, now: float) -> Pack | None:
        """The pack with the highest cell, if that cell is at the taper's limit."""
        packs = [p for p in self.pack_list() if self.status(p, now) == "online" and p.cells_valid and p.cell_max_v is not None]
        highest = max(packs, key=lambda p: p.cell_max_v or 0.0, default=None)
        return highest if highest is not None and (highest.cell_max_v or 0.0) >= self.settings.taper_cell_v else None

    async def _run_taper(self, now: float) -> None:
        """Near full, a pack ahead of the others starts it: the charge rate is lowered by one step (100 W) a minute while
        the highest cell of any pack is at the limit, held while all are below, never raised again until the controller
        reports 100 % or the system discharges; then the rate it had is written back. The lead in SoC only counts for
        the start: the others catch up while the rate is low, and the cell still needs it."""
        s, tp = self.settings, self.taper
        controller = self.controller_of()
        online = bool(controller and controller.online(now))
        power = (controller.power or 0.0) if online else 0.0
        floor = s.taper_min_w_pack * max(1, sum(1 for p in self.pack_list() if self.status(p, now) == "online"))
        if tp:
            reason = tp.get("release")
            if reason is None and not s.taper_enabled:
                reason = "switched off"
            if reason is None and not online:
                reason = "the controller is offline"
            if reason is None and (controller.get("SOC") or 0.0) >= TAPER_FULL_SOC:
                reason = "the controller reports 100 %"
            if reason is None:
                if power < -TAPER_CHARGE_W:
                    tp["discharge_since"] = tp.get("discharge_since") or now
                    if now - tp["discharge_since"] >= TAPER_DISCHARGE_S:
                        reason = "the system discharges"
                else:
                    tp.pop("discharge_since", None)
            if reason is not None:
                if now - tp.get("release_tried", 0.0) < TAPER_EVERY_S:
                    return
                tp["release_tried"] = now
                if await self._write_charge_rate(tp["restore"]):
                    self.log(f"charge taper ended ({reason}): charge rate back to {tp['restore']:.0f} W", None, "info", now)
                    self.taper = {}
                else:
                    tp["release"] = reason
                    self.log(f"charge taper: could not write the charge rate back ({tp['restore']:.0f} W), trying again", None, "warning", now)
                self.dirty = self.urgent = True
                return
            highest = self._pack_at_cell_limit(now)
            if highest is None or now - tp.get("step_at", 0.0) < TAPER_EVERY_S or power <= TAPER_CHARGE_W:
                return
            # Gently: one step below the limit, and only while a cell is still at the limit voltage
            target = max(floor, tp["limit"] - s.taper_step_w)
            if target < tp["limit"] and await self._write_charge_rate(target):
                self.log(
                    f"{highest.name} is at the cell limit ({highest.cell_max_v:.3f} V): charge rate {tp['limit']:.0f} → {target:.0f} W",
                    highest.name, "info", now,
                )
                tp.update(limit=target, leader=highest.topic)
                self.dirty = True
            tp["step_at"] = now
            return
        if not s.taper_enabled or not online or power <= TAPER_CHARGE_W or self.ha_get is None:
            return
        found = self._taper_leader(now)
        if found is None:
            return
        state = await self.ha_get(s.charge_rate_entity)
        try:
            restore = float(state["state"]) if state else None
        except (KeyError, TypeError, ValueError):
            restore = None
        if restore is None:
            return  # the rate to give back must be known first
        leader, lead = found
        # The first step: one step below the charge power that flows (the rate itself is far above it)
        target = max(floor, (power - s.taper_step_w) // 100 * 100)
        if target >= restore or not await self._write_charge_rate(target):
            return
        self.taper = {"restore": restore, "limit": target, "leader": leader.topic, "since": now, "step_at": now}
        self.log(
            f"{leader.name} is ahead ({leader.cell_max_v:.3f} V, +{lead:.1f} %): charge taper on, charge rate {restore:.0f} → {target:.0f} W",
            leader.name, "info", now,
        )
        self.dirty = self.urgent = True

    def _views(self, now: float) -> list[PackView]:
        return [
            PackView(p.topic, p.online(now), p.voltage, self.status(p, now) == "online", p.faulted, p.sleeping, p.current)
            for p in self.pack_list()
        ]

    def _queue_restore(self, now: float) -> None:
        controller = self.controller_of()
        for c in restore_all(self._views(now), controller.topic if controller else None):
            self._queue(c, now)

    def _others_in(self, pack: Pack, now: float) -> bool:
        others = [p for p in self.pack_list() if p.topic != pack.topic]
        return bool(others) and all(self.status(p, now) == "online" for p in others)

    def _expensive_now(self, now: float) -> bool:
        if not self.forecast:
            return False
        dt = datetime.fromtimestamp(now).astimezone()
        threshold = price_threshold(self.forecast, dt, self.settings.price_margin)
        price = self.forecast.price_at(dt)
        return threshold is not None and price is not None and price > threshold

    # --- balancing session -------------------------------------------------------------------------------------

    def _run_session(self, now: float) -> None:
        asleep = [p for p in self.pack_list() if p.online(now) and p.sleeping]
        if len(asleep) > 1:
            if not self.multi_sleep_said:
                self.multi_sleep_said = True
                names = ", ".join(p.name for p in asleep)
                self.log(f"more than one pack is balancing: {names}", None, "warning", now)
                self._notify("More than one pack is balancing", f"{names} are asleep at the same time. Only one should balance.")
        else:
            self.multi_sleep_said = False
        # A balancing nobody here started (the emulator's own page): follow it, so only one runs at a time
        if self.session is None:
            for pack in self.pack_list():
                if pack.online(now) and pack.sleeping:
                    model = self.models.get(pack.topic)
                    start = model.sleep_since if model and model.sleep_since else now
                    self.session = {"pack": pack.topic, "start": start, "planned_end": None, "by": "external", "confirmed": True, "stop_sent": None}
                    self.log("balancing started outside the pilot, following it", pack.name, "info", now)
                    break
            return

        pack = self.packs.get(self.session["pack"])
        if pack is None:
            self._end_session(now)
            return
        if pack.online(now) and pack.sleeping:
            if not self.session.get("confirmed"):
                self.session["confirmed"] = True
                self.log("pack is asleep, balancing", pack.name, "info", now)
        elif self.session.get("confirmed") and pack.online(now) and not pack.sleeping:
            self.log("balancing over, the pack is awake", pack.name, "info", now)
            self._end_session(now)
            self.dirty = self.urgent = True
            return
        elif not self.session.get("confirmed") and self.session.get("stop_sent") is not None:
            self.log("stopped before the pack went to sleep", pack.name, "info", now)
            self._end_session(now)
            self.dirty = self.urgent = True
            return
        elif not self.session.get("confirmed") and now - self.session["start"] > CONFIRM_S:
            self.log("the pack did not go to sleep after Start balancing - stopped again", pack.name, "warning", now)
            self._queue(Command(pack.topic, "STOPBALANCING", "1"))
            self._notify("Balancing did not start", f"{pack.name} did not go to sleep after Start balancing.")
            self._end_session(now)
            self.dirty = self.urgent = True
            return

        planned_end = self.session.get("planned_end")
        stop_sent = self.session.get("stop_sent")
        if planned_end and now >= planned_end and stop_sent is None:
            self.log(f"{self.settings.balancing_hours:.0f} h done, stopping the balancing", pack.name, "info", now)
            self._queue(Command(pack.topic, "STOPBALANCING", "1"))
            self.session["stop_sent"] = now
            self.dirty = True
        elif stop_sent is not None and pack.sleeping and now - stop_sent > STOP_RETRY_S and not self.session.get("stop_retried"):
            self._queue(Command(pack.topic, "STOPBALANCING", "1"))
            self.session["stop_retried"] = True
            self.log("still asleep after Stop balancing, sent it again", pack.name, "warning", now)
        elif (
            stop_sent is None
            and self.session.get("by") == "auto"
            and self.settings.auto_balancing
            and self._expensive_now(now)
        ):
            # Expensive now and the packs that are in hold no more than the reserve: give the capacity back
            sysfig = self.system(now)
            if sysfig["stored_kwh"] <= sysfig["reserve_kwh"] + 0.5:
                self.log("expensive hour and the other packs are empty: stopping the balancing early", pack.name, "warning", now)
                self._queue(Command(pack.topic, "STOPBALANCING", "1"))
                self.session["stop_sent"] = now
                self.dirty = True

    def _end_session(self, now: float) -> None:
        session = self.session
        if session:
            self.session_ended[session["pack"]] = now
        self.session = None

    def _candidate(self, now: float) -> tuple[Pack, str] | None:
        best: tuple[float, Pack, str] | None = None
        for pack in self.pack_list():
            model = self.models.get(pack.topic)
            if model is None:
                continue
            level, _ = model.need(self.settings, now)
            if level == "ok" or not pack.profile.balancing_command:
                continue  # a type that cannot be told to balance gets no plan; its need is still shown
            if not pack.auto_allowed:
                continue  # left out of auto balancing by the owner
            score = (2 if level == "needed" else 1) * 1000 + (model.last_delta or 0)
            if best is None or score > best[0]:
                best = (score, pack, level)
        return (best[1], best[2]) if best else None

    def _track_needed(self, now: float) -> None:
        """Remember when each pack first came to watch and to needed (the deadlines count from then). Both are kept
        while the need flaps (2 of the last 3 days), and forgotten once the pack is ok or has balanced since."""
        packs = {p.topic for p in self.pack_list()}
        for marks, levels in ((self.watch_since, ("watch", "needed")), (self.needed_since, ("needed",))):
            for topic in [t for t in marks if t not in packs]:
                del marks[topic]
                self.dirty = True
            for topic in packs:
                model = self.models.get(topic)
                level = model.need(self.settings, now)[0] if model else "ok"
                since = marks.get(topic)
                if level in levels and since is None:
                    marks[topic] = now
                    self.dirty = True
                elif since is not None and (
                    level == "ok" or (model is not None and model.last_balanced is not None and model.last_balanced > since)
                ):
                    del marks[topic]
                    self.dirty = True

    def deadline(self, topic: str, level: str) -> float | None:
        """Watch: within watch_within_days of first watch. Needed: within needed_within_days of first needed, or the
        watch deadline if that comes first."""
        out: list[float] = []
        if level in ("watch", "needed") and topic in self.watch_since:
            out.append(self.watch_since[topic] + self.settings.watch_within_days * 86400.0)
        if level == "needed" and topic in self.needed_since:
            out.append(self.needed_since[topic] + self.settings.needed_within_days * 86400.0)
        return min(out) if out else None

    def _run_plan(self, now: float) -> None:
        """Pick the pack that needs it most, find its window, and start it when auto is on."""
        self._track_needed(now)
        if self.session is not None or self.rejoin.active:
            self.plan = None
            return
        candidate = self._candidate(now)
        if candidate is None:
            self.plan = None
            return
        pack, level = candidate
        sysfig = self.system(now)
        cap, _ = self.capacity_kwh(pack)
        deadline = self.deadline(pack.topic, level)
        forecast = self._fresh_forecast(now)
        if forecast is None and self.forecast is not None:
            reason = f"the forecast is older than {FORECAST_MAX_AGE_S / 60:.0f} minutes ({self.forecast_error or 'not read'})"
        else:
            reason = self.forecast_error or "no price forecast yet"
        window = None
        online_kwh = sysfig["capacity_online_kwh"] if self.status(pack, now) == "online" else sysfig["capacity_online_kwh"] + cap
        # The search runs over a week of half hours: done again each minute, or at once when its inputs change
        key = (pack.topic, level, self.forecast_serial, deadline, round(cap, 1), round(online_kwh, 1), round(sysfig["reserve_kwh"], 1))
        cached = self._window_cache
        if forecast and cached and cached[0] == key and now - cached[1] < PLAN_EVERY_S:
            window, reason = cached[2], cached[3]
        elif forecast:
            window, reason = find_window(
                forecast,
                datetime.fromtimestamp(now).astimezone(),
                cap,
                online_kwh,
                sysfig["reserve_kwh"],
                self.settings,
                cheap_only=(level == "watch"),
                deadline=datetime.fromtimestamp(deadline).astimezone() if deadline is not None else None,
            )
            self._window_cache = (key, now, window, reason)
        self.plan = {
            "pack": pack.topic,
            "name": pack.name,
            "level": level,
            "window": window.to_dict() if window else None,
            "reason": reason,
            "deadline": deadline,
        }
        if window is None or window.provisional or not (window.start.timestamp() <= now < window.start.timestamp() + 1800):
            return
        blocker = self._start_blocker(pack, now)
        if blocker is None and (pack.soc or 0) < self.settings.start_soc:
            blocker = f"the pack is at {pack.soc or 0:.0f} %, needs {self.settings.start_soc:.0f} %"
        if blocker:
            self.plan["blocked"] = blocker
            return
        ended = self.session_ended.get(pack.topic)
        if ended is not None and now - ended < AUTO_AGAIN_AFTER_S:
            self.plan["blocked"] = "its last balancing ended less than 24 h ago"
            return
        if not self.settings.auto_balancing:
            said = f"{pack.topic}@{window.start.isoformat()}"
            if self.shadow_said != said:
                self.shadow_said = said
                self.log("the window is open: would start balancing now (auto is off)", pack.name, "info", now)
            self.plan["would_start"] = True
            return
        self._start_balancing(pack, "auto", now)

    def _start_blocker(self, pack: Pack, now: float) -> str | None:
        if not pack.profile.balancing_command:
            return f"a {pack.profile.name} pack cannot be told to balance"
        if self.session is not None:
            return "another balancing is running"
        if self.rejoin.active:
            return "the rejoin assist is running"
        if not self.mqtt_connected():
            return "MQTT is not connected"
        if self.status(pack, now) != "online":
            return f"the pack is {self.status(pack, now)}"
        if not self._others_in(pack, now):
            return "not all other packs are in"
        return None

    def _manual_blocker(self, pack: Pack, now: float) -> str | None:
        """The owner's rule holds for a button press too: not out while power is expensive and the capacity is missing."""
        forecast = self._fresh_forecast(now)
        if not forecast:
            return None  # no (fresh) forecast: the owner decides
        dt = datetime.fromtimestamp(now).astimezone()
        threshold = price_threshold(forecast, dt, self.settings.price_margin)
        if threshold is None or forecast.rates_end is None:
            return None
        hours = self.settings.balancing_hours
        sysfig = self.system(now)
        cap, _ = self.capacity_kwh(pack)
        window, reason = check_window(
            forecast, dt, hours, threshold, cap, sysfig["capacity_online_kwh"], sysfig["reserve_kwh"], self.settings, need_full=False
        )
        if window is None and reason.startswith("the other packs would not cover"):
            return f"not now: power gets expensive and {reason}"
        return None

    def _start_balancing(self, pack: Pack, by: str, now: float) -> None:
        hours = self.settings.balancing_hours
        self.session = {"pack": pack.topic, "start": now, "planned_end": now + hours * 3600.0, "by": by, "confirmed": False, "stop_sent": None}
        self.released.discard(pack.topic)
        self._queue(Command(pack.topic, "STARTBALANCING", "1"), now)
        self.log(f"start balancing for {hours:.0f} h ({by})", pack.name, "info", now)
        self.dirty = True

    def _run_balance_next(self, now: float) -> None:
        """'Balance at the next charge': once a charge stops with the controller's SoC (the one the inverter sees, not
        a pack's BMS that may have drifted) at the start level, the marked pack goes to balance, auto or not."""
        controller = self.controller_of()
        if controller is None or not controller.online(now) or controller.power is None:
            self.charge_idle_since = None
            return
        power = controller.power
        if power > NEXT_CHARGE_W:
            self.charging_seen = True
            self.charge_idle_since = None
            return
        if not self.charging_seen or power > NEXT_IDLE_W:
            self.charge_idle_since = None
            return
        self.charge_idle_since = self.charge_idle_since or now
        if now - self.charge_idle_since < NEXT_IDLE_S:
            return
        self.charging_seen = False  # this stop is taken
        self.charge_idle_since = None
        marked = [p for p in self.pack_list() if p.balance_next]
        if not marked:
            return
        soc = controller.get("SOC")
        if soc is None or soc < self.settings.start_soc:
            names = ", ".join(p.name for p in marked)
            self.log(f"the charge stopped at {soc if soc is not None else '?'} %: {names} waits for the next charge", None, "info", now)
            return
        # Several marked: the one with the largest delta near full goes first, the rest wait
        def delta(p: Pack) -> float:
            m = self.models.get(p.topic)
            return (m.last_delta or 0.0) if m else 0.0

        pack = max(marked, key=delta)
        blocker = self._start_blocker(pack, now)
        if blocker:
            self.log(f"balance at the next charge not started: {blocker}; it waits for the next charge", pack.name, "warning", now)
            return
        pack.balance_next = False
        self._start_balancing(pack, "next charge", now)
        self.dirty = self.urgent = True

    # --- rejoin assist -----------------------------------------------------------------------------------------

    def _run_rejoin(self, now: float) -> None:
        views = self._views(now)
        controller = self.controller_of()
        ctrl_topic = controller.topic if controller else None
        self._track_discharge(controller, now)
        self.rejoin_wait = None
        if self.rejoin.active:
            ctrl_online = bool(controller and controller.online(now))
            messages, cmds = self.rejoin.step(views, ctrl_topic, now, ctrl_online)
            for m in messages:
                self.log(m, None, "warning" if "stopped" in m or "gave up" in m or "did not" in m else "info", now)
            for c in cmds:
                self._queue(c, now)
            if messages:
                self.dirty = self.urgent = True
                if self.rejoin.result and self.rejoin.result != "done":
                    self._notify("Rejoin assist stopped", self.rejoin.result)
            return
        if not self.settings.auto_balancing or self.session is not None:
            return
        r = self.rejoin
        if r.result and r.result != "done" and r.result_at and now - r.result_at < REJOIN_COOLDOWN_S:
            return  # the last one failed: do not loop PAUSE/STOP/RESUME on the controller
        # Only for the highest pack: one below the others comes in by the controller's pre-join as they are discharged
        packs = [p for p in self.pack_list() if p.online(now) and p.voltage is not None]
        highest = max(packs, key=lambda p: p.voltage or 0.0, default=None)
        since = self.waiting_since.get(highest.topic) if highest else None
        if highest and since is not None and now - since >= REJOIN_AUTO_AFTER_S and self._above(highest, now):
            self.rejoin_wait = self._rejoin_waits(now)
            if self.rejoin_wait is None:
                refused = self.start_rejoin(highest.topic, now)
                self.rejoin_wait = {"why": "refused", "text": refused} if refused else None

    def _track_discharge(self, controller: Pack | None, now: float) -> None:
        power = controller.power if controller is not None and controller.online(now) else None
        gone = bool(self.discharge) and not 0 <= now - self.discharge[-1][0] <= CONTROLLER_GONE_S
        if power is None or power > REJOIN_CHARGE_W or gone:
            self.discharge.clear()
        if power is None or power > REJOIN_CHARGE_W:
            return
        self.discharge.append((now, power))
        while len(self.discharge) > 1 and now - self.discharge[1][0] >= REJOIN_DISCHARGE_S:
            self.discharge.popleft()

    def _discharging_steadily(self) -> bool:
        d = self.discharge
        if len(d) < 2 or d[-1][0] - d[0][0] < REJOIN_DISCHARGE_S:
            return False
        energy = sum(p0 * (t1 - t0) for (t0, p0), (t1, _) in zip(d, list(d)[1:]))
        return energy / (d[-1][0] - d[0][0]) <= -DISCHARGE_W

    def _rejoin_waits(self, now: float) -> dict[str, Any] | None:
        """Why the highest pack is not to be made the main pack yet, or None. While the others charge they come up to
        it by themselves, and with it alone on the bus the charge would only go into the fullest pack."""
        inside = [p for p in self.pack_list() if self.status(p, now) == "online"]
        figures = self.system(now)
        left = figures["stored_kwh"] - figures["reserve_kwh"]
        known = bool(inside) and all(self.energy_kwh(p) is not None for p in inside)
        if known and left <= OTHERS_MIN_KWH:
            return None  # the others are nearly empty: now, as long as the system discharges (Rejoin.start checks it)
        if not self._discharging_steadily():
            return {"why": "discharge"}
        forecast = self._fresh_forecast(now)
        if forecast is None or not known:
            return None
        charge = next_charge(forecast, datetime.fromtimestamp(now).astimezone(), REJOIN_CHARGE_WITHIN, REJOIN_CHARGE_KWH)
        if charge is None or left - charge[1] < OTHERS_MIN_KWH:
            return None  # no charge soon, or the others do not last until it
        return {"why": "charge", "at": charge[0].timestamp()}

    def start_rejoin(self, topic: str, now: float | None = None) -> str | None:
        now = now or time.time()
        if self.session is not None:
            return "a balancing is running"
        if not self.mqtt_connected():
            return "MQTT is not connected"
        controller = self.controller_of(self.packs.get(topic))
        online = bool(controller and controller.online(now))
        error, cmds = self.rejoin.start(
            self._views(now), controller.topic if controller else None, online, controller.power if online else None, now
        )
        if error is None:
            main = self.packs.get(self.rejoin.pack or "")
            self.log("rejoin assist: Pause charge/discharge on the controller, then Open Contactors (STOP) and Resume charge/discharge, so it closes the highest pack first", main.name if main else None, "info", now)
            for c in cmds:
                self._queue(c, now)
            self.dirty = self.urgent = True
        return error

    # --- commands ----------------------------------------------------------------------------------------------

    def _queue(self, cmd: Command, now: float | None = None) -> None:
        cmd.at = cmd.at or now or time.time()
        self.queue.append(cmd)
        self.dirty = self.urgent = True  # saved now: a restart must not lose a RESUME

    async def _send_queue(self, now: float) -> None:
        while self.queue and self.publisher and now - self.last_command_at >= COMMAND_GAP_S:
            cmd = self.queue[0]
            name = self.packs[cmd.topic].name if cmd.topic in self.packs else cmd.topic
            if cmd.command == "STARTBALANCING" and now - cmd.at > START_STALE_S:
                # Checked when it was queued, not now: too old to trust
                self.queue.popleft()
                self.log("Start balancing could not be sent in time - dropped", name, "warning", now)
                if self.session and self.session["pack"] == cmd.topic and not self.session.get("confirmed"):
                    self._end_session(now)
                self.dirty = self.urgent = True
                continue
            ok = await self.publisher(f"{cmd.topic}/command/{cmd.command}", cmd.payload)
            if not ok:
                return  # kept in the queue, tried again on the next tick
            self.queue.popleft()
            self.last_command_at = now
            if cmd.command in ("STOP", "PAUSE"):
                self.held[cmd.topic] = {"at": None, "tries": 0}
            elif cmd.command == "RESUME" and cmd.topic in self.held:
                self.held[cmd.topic]["at"] = now
            self.rejoin.sent(cmd, now)  # its waits count from when a command went out
            self.dirty = self.urgent = True
            self.log(f"sent {BUTTON_NAMES.get(cmd.command, cmd.command)}", name, "info", now)
            return  # one per tick: the gap is kept even when ticks come fast

    def _check_held(self, now: float) -> None:
        """Every emulator the pilot opened or paused must end up in again. RESUME is not retained on MQTT and an
        emulator keeps an equipment stop over a reboot while reporting RUNNING, so watch it carry current."""
        for topic, h in list(self.held.items()):
            pack = self.packs.get(topic)
            if pack is None or pack.role == "ignore":
                del self.held[topic]
                continue
            pending = any(c.topic == topic and c.command in ("RESUME", "STOP", "PAUSE") for c in self.queue)
            if h.get("at") is None:
                in_use = self.rejoin.active and (topic in self.rejoin.isolated or pack.role == "controller")
                if not in_use and not pending:
                    self._queue(Command(topic, "RESUME"), now)
                    self.log("opened by the pilot and nothing lets it in again: RESUME", pack.name, "warning", now)
                continue
            if pending or not pack.online(now) or pack.sleeping:
                continue
            # A pack let in again may wait a long time, without current, for the controller's pre-join
            done = not pack.paused or (pack.role == "pack" and abs(pack.current or 0.0) >= PACK_IDLE_A)
            if done:
                del self.held[topic]
                self.dirty = True
                continue
            others = [p for p in self.pack_list() if p.topic != topic and p.online(now) and not p.sleeping]
            if sum(abs(p.current or 0.0) for p in others) < SYSTEM_CURRENT_A:
                h["at"] = now  # no load on the system: an idle pack proves nothing, look again later
                continue
            if now - h["at"] >= HELD_RETRY_S:
                h["tries"] = h.get("tries", 0) + 1
                if h["tries"] > HELD_TRIES:
                    del self.held[topic]
                    self.log("still carries no current after many RESUMEs - check it on the emulator's page", pack.name, "warning", now)
                    self._notify("Pack may still be open", f"{pack.name} has carried no current since the pilot let it in again.")
                    continue
                h["at"] = now
                self._queue(Command(topic, "RESUME"), now)
                self.log("no current since RESUME: sending RESUME again", pack.name, "info", now)

    def _notify(self, title: str, message: str) -> None:
        if self.notifier:
            self._pending_notes.append((title, message))

    async def flush_notes(self) -> None:
        while self._pending_notes and self.notifier:
            title, message = self._pending_notes.pop(0)
            await self.notifier(f"BE Interunit: {title}", message)

    # --- actions from the web UI and Home Assistant ------------------------------------------------------------

    def action(self, action: str, topic: str | None = None, now: float | None = None) -> str | None:
        """Returns why it was refused, or None."""
        now = now or time.time()
        pack = self.packs.get(topic) if topic else None
        if action == "start_balancing":
            if pack is None or pack.role != "pack":
                return "unknown pack"
            blocker = self._start_blocker(pack, now) or self._manual_blocker(pack, now)
            if blocker:
                return blocker
            self._start_balancing(pack, "manual", now)
            return None
        if action == "stop_balancing":
            if pack is None or pack.role != "pack":
                return "unknown pack"
            if not pack.profile.balancing_command:
                return f"a {pack.profile.name} pack cannot be told to balance"
            self._queue(Command(pack.topic, "STOPBALANCING", "1"))
            if self.session and self.session["pack"] == pack.topic:
                self.session["stop_sent"] = now
            self.log("stop balancing (manual)", pack.name, "info", now)
            self.dirty = True
            return None
        if action == "rejoin_assist":
            target = topic or next((t for t in self._waiting(now)), None)
            if target is None:
                return "no pack is waiting to join"
            return self.start_rejoin(target, now)
        if action == "abort_all":
            if self.session:
                p = self.packs.get(self.session["pack"])
                if p:
                    self._queue(Command(p.topic, "STOPBALANCING", "1"))
                self.session["stop_sent"] = now
            controller = self.controller_of()
            if self.rejoin.active:
                for c in self.rejoin.abort("abort pressed", self._views(now), controller.topic if controller else None, now):
                    self._queue(c, now)
            else:
                self._queue_restore(now)
            self.log("abort all pressed", None, "warning", now)
            self.dirty = True
            return None
        if action == "calibrate_bms":
            return self.calibrate_to_bms(now)
        return f"unknown action {action}"

    def calibrate_to_bms(self, now: float) -> str | None:
        """Pressed in the settings: every pack that is online gets the BMS's own energy figure. Packs that sleep,
        balance or are out keep their count, as their values are frozen or missing."""
        done = 0
        for pack in self.pack_list():
            soc = pack.get("SOC") if pack.get("SOC") is not None else pack.soc
            if self.status(pack, now) != "online" or soc is None:
                continue
            model = self.models.setdefault(pack.topic, PackModel())
            old, new = model.calibrate(pack, float(soc), now, self.settings)
            before = "-" if old is None else f"{old / 1000:.2f}"
            self.log(f"calibrated to the BMS: {before} -> {new / 1000:.2f} kWh above the minimum (SoC {soc:.1f} %)", pack.name, "info", now)
            done += 1
        if not done:
            return "no pack is online"
        self.dirty = self.urgent = True
        return None

    def set_pack(
        self,
        topic: str,
        name: str | None,
        role: str | None,
        controller: str | None,
        profile: str | None = None,
        auto_allowed: bool | None = None,
        balance_next: bool | None = None,
    ) -> str | None:
        pack = self.packs.get(topic)
        if pack is None:
            return "unknown emulator"
        if any(v is not None and not isinstance(v, bool) for v in (auto_allowed, balance_next)):
            return "auto_allowed and balance_next must be true or false"
        if auto_allowed is not None and auto_allowed != pack.auto_allowed:
            pack.auto_allowed = auto_allowed
            self.log("may be balanced automatically" if auto_allowed else "left out of auto balancing", pack.name, "info")
        if balance_next is not None and balance_next != pack.balance_next:
            pack.balance_next = balance_next
            self.log("balance at the next charge" if balance_next else "balance at the next charge: cancelled", pack.name, "info")
        if any(v is not None and not isinstance(v, str) for v in (name, role, controller, profile)):
            return "name, role, controller and battery type must be text"
        if profile is not None and profile not in PROFILES:
            return f"battery type must be one of {', '.join(PROFILES)}"
        if role is not None:
            if role not in ("pack", "controller", "ignore"):
                return "role must be pack, controller or ignore"
            pack.role = role
            pack.role_manual = True
        if name is not None and name.strip():
            pack.name = name.strip()[:40]
        if controller is not None:
            pack.controller = controller or None
        if profile is not None and profile != pack.profile_key:
            pack.profile_key = profile
            self.log(f"battery type set to {pack.profile.name}", pack.name, "info")
        self.dirty = True
        return None

    def update_settings(self, data: dict[str, Any]) -> list[str]:
        errors = self.settings.update(data)
        if not errors:
            self.log(f"settings changed: {', '.join(data)}", None, "info")
            self.dirty = True
            self._window_cache = None  # the window is searched again with the new settings
            if any(k in data for k in ("price_service", "price_entry_id", "predbat_rates_entity", "predbat_soc_entity")):
                self.forecast_at = 0.0  # read the forecast again at the next tick
        return errors

    # --- what the UI and Home Assistant see --------------------------------------------------------------------

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        now = now or time.time()
        packs = []
        for pack in self.pack_list():
            model = self.models.get(pack.topic) or PackModel()
            cap, source = self.capacity_kwh(pack)
            level, reason = model.need(self.settings, now)
            d = pack.to_dict(now)
            left = self.remaining_usable_kwh(pack.remaining_wh, cap) if pack.remaining_wh is not None else None
            smooth = model.bms_wh if model.bms_wh is not None else model.energy_wh
            d.update(
                {
                    "status": self.status(pack, now),
                    "capacity_kwh": round(cap, 2),
                    "capacity_source": source,
                    "bms_capacity_kwh": round(model.bms_estimate_wh / 1000.0, 2) if model.bms_estimate_wh else None,
                    "learned_capacity_kwh": round(model.learned_wh / 1000.0, 2) if model.learned_wh else None,
                    "capacity_measured_at": (model.counted_capacity(now) or model.full_capacity(now) or {}).get("t"),
                    "capacity_readings": model.cap_readings[-20:],
                    "energy_kwh": round(self.energy_kwh(pack), 2) if model.energy_wh is not None else None,
                    "bms_energy_kwh": round(self.bms_energy_kwh(pack), 2) if self.bms_energy_kwh(pack) is not None else None,
                    "bms_smooth_kwh": round(self.bms_smooth_kwh(pack), 2) if model.bms_wh is not None else None,
                    # For the page, above the inverter's minimum: the BMS-based energy and what the BMS says is left
                    "stored_usable_kwh": round(smooth / 1000.0, 2) if smooth is not None else None,
                    "remaining_usable_kwh": round(left, 2) if left is not None else None,
                    "remaining_diff_kwh": round(smooth / 1000.0 - left, 2) if smooth is not None and left is not None else None,
                    "bms_diff_kwh": round(self.energy_kwh(pack) - self.bms_energy_kwh(pack), 2)
                    if model.energy_wh is not None and self.bms_energy_kwh(pack) is not None
                    else None,
                    "usable_kwh": round(cap * (1.0 - self.settings.inverter_min_soc / 100.0), 2),
                    "energy_usable_kwh": round(model.energy_wh / 1000.0, 2) if model.energy_wh is not None else None,
                    "energy_anchor": model.anchor,
                    "delta_at_full_mv": model.last_delta,
                    "delta_daily": model.delta_daily[-14:],
                    "need": level,
                    "need_reason": reason,
                    "last_balanced": model.last_balanced,
                    "balancing_log": model.balancing_log[-10:],
                    "recommended_hours": model.recommended_hours(model.last_delta),
                    "voltage_gap": self.voltage_gap(pack, now),
                    "cells": pack.cells_dict(),
                }
            )
            packs.append(d)
        session = None
        if self.session:
            p = self.packs.get(self.session["pack"])
            session = {**self.session, "name": p.name if p else self.session["pack"]}
        return {
            "version": VERSION,
            "now": now,
            "mqtt_connected": self.mqtt_connected(),
            "settings": self.settings.to_dict(),
            "profiles": [p.to_dict() for p in PROFILES.values()],
            "system": self.system(now, shown=True),
            "packs": packs,
            "emulators": [p.to_dict(now) for p in self.packs.values() if p.role != "pack"],
            "session": session,
            "plan": self.plan,
            "rejoin": {**self.rejoin.to_dict(), "waiting": [self.packs[t].name for t in self._waiting(now)], "wait": self.rejoin_wait},
            "forecast": self._forecast_view(now),
            "compare": self.compare,
            "inverter": self.inverter,
            "taper": {k: v for k, v in self.taper.items() if k in ("restore", "limit", "leader", "since", "release")},
            "queue": [c.to_dict() for c in self.queue],
            "events": list(self.events)[-60:],
        }

    def _forecast_view(self, now: float) -> dict[str, Any] | None:
        if not self.forecast:
            return {"error": self.forecast_error} if self.forecast_error else None
        start = datetime.fromtimestamp(now - 3600).astimezone()
        end = datetime.fromtimestamp(now + (self.settings.plan_days + 1) * 86400).astimezone()
        rates_end = self.forecast.rates_end
        soc_end = self.forecast.soc_end
        return {
            "rates": [[t.timestamp(), v] for t, v in self.forecast.rates if start <= t <= end],
            "rates_end": rates_end.timestamp() if rates_end else None,
            "soc_kwh": [[t.timestamp(), v] for t, v in self.forecast.soc_points(start, end)],
            "soc_end": soc_end.timestamp() if soc_end else None,
            "soc_max_kwh": self.forecast.soc_max_kwh,
            "price_source": self.forecast.price_source,
            "error": self.forecast_error,
        }

    def history_of(self, topic: str) -> list[list[Any]]:
        return list(self.history.get(topic, []))
