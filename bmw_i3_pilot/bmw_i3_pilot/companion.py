"""The companion integration: copied into Home Assistant's custom_components by the add-on and announced through
Supervisor discovery, so after one restart "BMW i3 Battery Pilot" shows as found under Devices & services - with the
main figures and the buttons. No HACS: the add-on keeps it at its own version."""

from __future__ import annotations

import filecmp
import logging
import os
import shutil
import socket
from pathlib import Path

_LOGGER = logging.getLogger(__name__)
DOMAIN = "bmw_i3_battery_control"
SOURCE = Path(__file__).parent.parent / "integration" / DOMAIN
TARGET = Path("/homeassistant/custom_components") / DOMAIN


def _same(a: Path, b: Path) -> bool:
    if not b.is_dir():
        return False
    cmp = filecmp.dircmp(a, b, ignore=["__pycache__"])
    if cmp.left_only or cmp.diff_files:
        return False
    # dircmp compares shallowly (size and time); compare the bytes of the common files to be sure
    _, mismatch, errors = filecmp.cmpfiles(a, b, cmp.common_files, shallow=False)
    if mismatch or errors:
        return False
    return all(_same(a / d, b / d) for d in cmp.common_dirs if d != "__pycache__")


def install() -> bool:
    """Copy the integration in when it is missing or different. True when Home Assistant must restart to load it."""
    if not SOURCE.is_dir() or not TARGET.parent.parent.is_dir():
        return False
    if _same(SOURCE, TARGET):
        return False
    new = not TARGET.exists()
    try:
        TARGET.parent.mkdir(exist_ok=True)
        if TARGET.exists():
            shutil.rmtree(TARGET)
        shutil.copytree(SOURCE, TARGET, ignore=shutil.ignore_patterns("__pycache__"))
    except OSError:
        _LOGGER.warning("Could not install the companion integration", exc_info=True)
        return False
    _LOGGER.info("Companion integration %s - restart Home Assistant to load it", "installed" if new else "updated")
    return True


async def announce(session) -> None:  # type: ignore[no-untyped-def]
    """Tell Home Assistant where the add-on's API is (shows up as discovered)."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return
    try:
        async with session.post(
            "http://supervisor/discovery",
            headers={"Authorization": f"Bearer {token}"},
            json={"service": DOMAIN, "config": {"host": socket.gethostname(), "port": int(os.environ.get("PORT", 8099))}},
        ) as r:
            if r.status >= 400:
                _LOGGER.info("Discovery not accepted (%s)", r.status)
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Discovery failed", exc_info=True)
