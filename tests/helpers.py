"""Payloads shaped like Battery-Emulator's /info for one BMW i3 pack."""

from __future__ import annotations

import json
from typing import Any


def info(
    soc: float = 78.0,
    voltage: float = 384.8,
    current: float = 0.0,
    power: float | None = None,
    cell_min: float = 4.006,
    cell_max: float = 4.014,
    remaining: float = 11354.0,
    total: float = 22040.0,
    soh: float = 84.0,
    bms: str = "ACTIVE",
    balancing: str = "Ready",
    pause: str = "RUNNING",
    havrla: float | None = None,
    **extra: Any,
) -> dict[str, Any]:
    d: dict[str, Any] = {
        "bms_status": bms,
        "pause_status": pause,
        "SOC_real": soc,
        "state_of_health": soh,
        "battery_voltage": voltage,
        "battery_current": current,
        "stat_batt_power": power if power is not None else round(voltage * current),
        "cell_max_voltage": cell_max,
        "cell_min_voltage": cell_min,
        "cell_voltage_delta": round((cell_max - cell_min) * 1000),
        "total_capacity": total,
        "remaining_capacity_real": remaining,
        "balancing_active_cells": 0,
        "balancing_status": balancing,
        "emulator_status": "OK",
        "software_version": "v13.6.0dev",
    }
    if havrla is not None:
        d["bmwi3_soc_havrla"] = havrla
    d.update(extra)
    return d


def raw(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload).encode()
