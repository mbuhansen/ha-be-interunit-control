"""JSON files in the data folder, written atomically (a crash mid-write never leaves half a file)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)


class Store:
    def __init__(self, folder: str | os.PathLike[str]) -> None:
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def load(self, name: str) -> dict[str, Any]:
        path = self.folder / f"{name}.json"
        try:
            with path.open(encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            _LOGGER.warning("Could not read %s, starting from empty", path, exc_info=True)
            return {}

    def save(self, name: str, data: dict[str, Any]) -> None:
        path = self.folder / f"{name}.json"
        tmp = path.with_suffix(".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(data, f, separators=(",", ":"))
            os.replace(tmp, path)
        except OSError:
            _LOGGER.warning("Could not write %s", path, exc_info=True)
