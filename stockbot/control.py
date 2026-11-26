"""Small JSON files shared with other local tools (for example the companion dashboard).

* ``status.json`` is written by the bot: connection, positions, signals, recent events.
* ``control.json`` is read by the bot: ``{"paused": true}`` stops new orders until it is false again.

Files are written atomically (temporary file + rename), so a reader never sees half a file.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

log = logging.getLogger(__name__)

REPLACE_RETRIES = 5
REPLACE_RETRY_SEC = 0.02


def write_json_atomic(path: str, data: Any) -> None:
    """Write ``data`` as JSON to ``path`` without ever leaving a partial file behind."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    temp_path = f"{path}.{os.getpid()}.tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=False)
    for attempt in range(REPLACE_RETRIES):
        try:
            os.replace(temp_path, path)
            return
        except PermissionError:
            # Windows refuses the rename while another process has the target open for a moment.
            if attempt == REPLACE_RETRIES - 1:
                os.remove(temp_path)
                raise
            time.sleep(REPLACE_RETRY_SEC)


class ControlFile:
    """Reads the pause switch; the file is only parsed again when it changes on disk."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.paused = False
        self._stamp: tuple[int, int] | None = None

    def refresh(self) -> bool:
        """Re-read the file if it changed. Returns True when the pause state changed."""
        try:
            info = os.stat(self.path)
        except FileNotFoundError:
            stamp = None
        else:
            stamp = (info.st_mtime_ns, info.st_size)
        if stamp == self._stamp:
            return False
        self._stamp = stamp

        paused = False
        if stamp is not None:
            try:
                with open(self.path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                paused = bool(data.get("paused", False)) if isinstance(data, dict) else False
            except (OSError, ValueError) as exc:
                log.warning("Cannot read control file %s (%s); keeping paused=%s", self.path, exc, self.paused)
                return False

        changed = paused != self.paused
        self.paused = paused
        if changed:
            log.warning("Trading %s by control file %s", "PAUSED" if paused else "RESUMED", self.path)
        return changed
