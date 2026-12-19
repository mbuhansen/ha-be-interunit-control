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
from datetime import datetime
from statistics import median
from typing import Any, Awaitable, Callable

from . import VERSION
from .balancing import Forecast, check_window, find_window, parse_open_spot, parse_series, price_threshold
from .model import PackModel
from .pack import Pack
from .profiles import PROFILES
from .rejoin import Command, PackView, Rejoin, restore_all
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
STOP_REARM_SOC = 2.0  # a new stop at the same limit counts once the SoC has been this far from it
JOIN_GAP_V = 1.5  # the emulator's own limit for letting a pack in
SYSTEM_CURRENT_A = 3.0
START_HOLD_S = 120.0  # after a start the figures keep a pack that was in, until its first /info or this long
HOLD_MAX_OFF_S = 600.0  # but not when the add-on was stopped longer than this
DROPOUT_HOLD_S = 300.0  # a pack that drops out is still counted in the shown figures this long (Predbat runs every 5 min)
BALANCING_HOLD_MIN_KWH = 2.0  # a pack balancing for the pilot is counted while the others hold more than this above the minimum
REJOIN_HOLD_S = 2 * 3600.0  # and after Stop balancing, while it wakes up and comes back in, at most this long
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
        # A pack whose balancing for the pilot just ended, still counted until it is in again: {"pack", "until", ...}
        self.rejoin_hold: dict[str, Any] | None = state.get("rejoin_hold")
        self.rejoin = Rejoin(state.get("rejoin"))
        self.events: deque[dict[str, Any]] = deque(state.get("events") or [], maxlen=EVENTS_KEPT)
        history = store.load("history")
        self.history: dict[str, deque[list[Any]]] = {t: deque(v, maxlen=HISTORY_KEPT) for t, v in history.items()}
        self.history_at: dict[str, float] = {}
        self.waiting_since: dict[str, float] = {}
        self.last_in: dict[str, float] = {}  # when each pack was last seen in (status online): see _held_after_dropout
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
                # Also the packs held for a drop-out or a balancing: kept through a restart until they are heard
                "online": [
                    p.topic
                    for p in self.pack_list()
                    if self._held_at_start(p, now)
                    or self.status(p, now) == "online"
                    or self._held_after_dropout(p, now)
                    or self._balancing_hold(p, now) is not None
                ],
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
                "rejoin_hold": self.rejoin_hold,
                "watch_since": self.watch_since,
                "needed_since": self.needed_since,
                "taper": self.taper,
                "stop_done": self.stop_done,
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
        others = [
            p.voltage
            for p in self.pack_list()
            if p.topic != pack.topic and p.voltage is not None and p.online(now) and not p.sleeping and not p.paused
        ]
        if pack.voltage is None or not others:
            return None
        return round(pack.voltage - median(others), 2)

    def _waiting(self, now: float) -> list[str]:
        """Packs that have looked left out long enough to count as waiting to reconnect."""
        return [t for t, since in self.waiting_since.items() if t in self.packs and now - since >= WAITING_S]

    def _update_waiting(self, now: float) -> None:
        """A pack is left out when the others carry current and it does not, or its voltage is too far off."""
        for pack in self.pack_list():
            if not pack.online(now) or pack.sleeping or pack.paused or pack.faulted:
                self.waiting_since.pop(pack.topic, None)
                continue
            others = [p for p in self.pack_list() if p.topic != pack.topic and p.online(now) and not p.sleeping and not p.paused]
            others_current = sum(abs(p.current or 0.0) for p in others)
            idle = abs(pack.current or 0.0) < PACK_IDLE_A
            gap = self.voltage_gap(pack, now)
            out = idle and ((others_current > SYSTEM_CURRENT_A) or (gap is not None and abs(gap) > JOIN_GAP_V))
            if out:
                self.waiting_since.setdefault(pack.topic, now)
            else:
                self.waiting_since.pop(pack.topic, None)
        for pack in self.pack_list():
            self._mark_in(pack, now)

    def _mark_in(self, pack: Pack, now: float) -> bool:
        """Note when a pack is in: the shown figures keep it for a short drop-out from then. True if it is in."""
        if self.status(pack, now) == "online":
            self.last_in[pack.topic] = now
            if self.rejoin_hold is not None and self.rejoin_hold.get("pack") == pack.topic:
                self.rejoin_hold = None  # in again after its balancing
                self.dirty = True
            return True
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
        return model.energy_wh / 1000.0 + cap * self.settings.inverter_min_soc / 100.0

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
        """In a moment ago (offline, not heard, paused, fault, waiting): still counted in the shown figures for
        DROPOUT_HOLD_S, so an emulator update or a short gap does not reach Predbat. Never a pack that is asleep."""
        last = self.last_in.get(pack.topic)
        return last is not None and 0 <= now - last < DROPOUT_HOLD_S and not pack.sleeping

    def _balancing_hold(self, pack: Pack, now: float) -> dict[str, Any] | None:
        """A balancing the pilot started: the pack is still counted in the shown figures while it sleeps within the
        hours it set, and after Stop balancing while it wakes up and comes back in, at most REJOIN_HOLD_S. Not one
        started on the emulator's own page, and never once the emulator is offline or not heard. Returns the record
        that carries the hold (the session, or rejoin_hold once the session has ended), or None."""
        if not pack.online(now):
            return None
        session = self.session
        if session is not None and session.get("pack") == pack.topic:
            if session.get("by") == "external" or session.get("planned_end") is None:
                return None
            stop_sent = session.get("stop_sent")
            if stop_sent is None:
                return session if pack.sleeping and now < session["planned_end"] else None
            return session if 0 <= now - stop_sent < REJOIN_HOLD_S else None
        hold = self.rejoin_hold
        if hold is not None and hold.get("pack") == pack.topic and now < hold.get("until", 0.0):
            return hold if self.status(pack, now) != "online" else None
        return None

    def system(self, now: float, shown: bool = False) -> dict[str, Any]:
        """shown: for the page and Home Assistant. Right after a start the packs that were in are counted until they
        are heard, and with no pack in the figures are None (unknown), never 0: Predbat would take it as an empty
        battery. A pack that drops out for a moment, or sleeps in a balancing the pilot started, is still counted
        there too (packs_held), with the energy it had. The decisions use the plain figures: only packs that are in,
        and 0 without any."""
        packs = self.pack_list()
        base = self.settings.inverter_min_soc
        total_kwh = 0.0
        # What is really in: the controller only sees these, and the hold for a balancing depends on them
        in_kwh = in_stored = 0.0
        counted: list[Pack] = []
        pending: list[Pack] = []
        for pack in packs:
            total_kwh += self.capacity_kwh(pack)[0]
            if self._mark_in(pack, now):
                counted.append(pack)
                in_kwh += self.capacity_kwh(pack)[0]
                in_stored += self.energy_kwh(pack) or 0.0
            elif shown:
                pending.append(pack)
        held: list[str] = []
        # The others: what is in, held at start or held for a drop-out. A pack held at start is physically in, so the
        # controller sees it; a short drop-out also counts as the others when the hold for a balancing is weighed
        others_kwh, others_stored = in_kwh, in_stored
        for pack in pending:
            start = self._held_at_start(pack, now)
            if start or self._held_after_dropout(pack, now):
                counted.append(pack)
                cap, energy = self.capacity_kwh(pack)[0], self.energy_kwh(pack) or 0.0
                others_kwh += cap
                others_stored += energy
                if start:
                    in_kwh += cap
                    in_stored += energy
                else:
                    held.append(pack.name)
        for pack in pending:
            record = None if pack in counted else self._balancing_hold(pack, now)
            if record is None:
                continue
            if others_stored - others_kwh * base / 100.0 > BALANCING_HOLD_MIN_KWH and not record.get("hold_released"):
                counted.append(pack)
                held.append(pack.name)
            elif not record.get("hold_released"):
                # Released for the rest of this balancing: back and forth around the limit would reach Predbat
                record["hold_released"] = True
                self.dirty = True
                self.log("the other packs are nearly empty: the balancing pack is no longer counted", pack.name, "info", now)
        online_kwh = stored_kwh = bms_kwh = 0.0
        bms_complete = True
        for pack in counted:
            online_kwh += self.capacity_kwh(pack)[0]
            energy = self.energy_kwh(pack)
            if energy is not None:
                stored_kwh += energy
            bms = self.bms_energy_kwh(pack)
            if bms is None:
                bms_complete = False
            else:
                bms_kwh += bms
        out = [p.name for p in packs if p not in counted]
        controller = self.controller_of()
        ctrl_wh = controller.remaining_wh if controller is not None and controller.online(now) else None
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
            "packs_held": held,  # out right now, but still counted: a short drop-out or a balancing the pilot started
            "reserve_kwh": round(reserve, 2) if known else None,  # where the inverter stops: Predbat's reserve
            # What can be taken out above the inverter's minimum
            "usable_online_kwh": round(online_kwh * share, 2) if known else None,
            "stored_usable_kwh": round(max(0.0, stored_kwh - reserve), 2) if known else None,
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
        as a stop at the minimum, or the SoC it stopped at would become the stored energy."""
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
            return
        soc = controller.get("SOC")  # the SoC the inverter sees
        power = controller.power
        if soc is None or power is None:
            return
        idle = abs(power) < STOP_IDLE_W
        limits = {"full": self.max_soc(), "empty": self.min_soc()}
        for kind, limit in limits.items():
            at_limit = soc >= limit - STOP_SOC_MARGIN if kind == "full" else soc <= limit + STOP_SOC_MARGIN
            away = soc < limit - STOP_REARM_SOC if kind == "full" else soc > limit + STOP_REARM_SOC
            if away and self.stop_done.get(kind):
                self.stop_done[kind] = False
                self.dirty = True
            if not (at_limit and idle) or self.stop_done.get(kind):
                self.stop_since.pop(kind, None)
                continue
            since = self.stop_since.setdefault(kind, now)
            if now - since < STOP_HOLD_S:
                continue
            self.stop_done[kind] = True
            self.stop_since.pop(kind, None)
            for pack in self.pack_list():
                if self.status(pack, now) != "online":
                    continue
                model = self.models.setdefault(pack.topic, PackModel())
                setter = model.set_full if kind == "full" else model.set_empty
                for message in setter(pack, now, self.settings):
                    self.log(message, pack.name, "info", now)
            word = "maximum" if kind == "full" else "minimum"
            self.log(f"the inverter stopped at its {word} SoC ({limit:.0f} %)", None, "info", now)
            self.dirty = self.urgent = True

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
            if session.get("by") != "external" and session.get("confirmed") and not session.get("hold_released"):
                # Awake again: still counted while it comes back in, until the time left after Stop balancing
                since = session.get("stop_sent") or now
                self.rejoin_hold = {"pack": session["pack"], "until": since + REJOIN_HOLD_S}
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
        self.rejoin_hold = None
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
        for pack in self.pack_list():
            since = self.waiting_since.get(pack.topic)
            if since is not None and now - since >= REJOIN_AUTO_AFTER_S:
                self.start_rejoin(pack.topic, now)
                return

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
            d.update(
                {
                    "status": self.status(pack, now),
                    "capacity_kwh": round(cap, 2),
                    "capacity_source": source,
                    "bms_capacity_kwh": round(model.bms_estimate_wh / 1000.0, 2) if model.bms_estimate_wh else None,
                    "learned_capacity_kwh": round(model.learned_wh / 1000.0, 2) if model.learned_wh else None,
                    "capacity_measured_at": (model.counted_capacity(now) or model.held_capacity(now) or {}).get("t"),
                    "capacity_readings": model.cap_readings[-20:],
                    "energy_kwh": round(self.energy_kwh(pack), 2) if model.energy_wh is not None else None,
                    "bms_energy_kwh": round(self.bms_energy_kwh(pack), 2) if self.bms_energy_kwh(pack) is not None else None,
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
            "rejoin": {**self.rejoin.to_dict(), "waiting": [self.packs[t].name for t in self._waiting(now)]},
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
