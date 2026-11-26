"""Logging for long-running processes.

* One new, timestamped log file per run (``logs/stockbot_20261126_193000.log``).
* Size-based rotation inside a run, so a bot that runs for weeks never writes one huge file.
* Clean-up at start-up: log files older than ``keep_days`` are deleted, then the oldest files are
  deleted until the folder is below ``max_total_mb``.
* Nothing is buffered in memory: records go straight to the console and the file.
"""

from __future__ import annotations

import logging
import os
import sys
import time
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler

from .paths import resolve

LOG_FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-8s %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
BYTES_PER_MB = 1024 * 1024
SECONDS_PER_DAY = 86400

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LogSettings:
    level: str = "INFO"
    folder: str = "logs"
    max_file_mb: float = 10.0
    backup_count: int = 5
    keep_days: int = 14
    max_total_mb: float = 200.0


def setup_logging(settings: LogSettings, app_name: str) -> str:
    """Configure the root logger and return the path of this run's log file."""
    folder = resolve(settings.folder)
    os.makedirs(folder, exist_ok=True)
    removed = cleanup_old_logs(folder, app_name, settings.keep_days, settings.max_total_mb)

    log_path = os.path.join(folder, f"{app_name}_{time.strftime('%Y%m%d_%H%M%S')}.log")
    formatter = logging.Formatter(LOG_FORMAT, DATE_FORMAT)

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=int(settings.max_file_mb * BYTES_PER_MB),
        backupCount=settings.backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)

    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()
    root.setLevel(settings.level.upper())
    root.addHandler(file_handler)
    root.addHandler(console_handler)
    logging.captureWarnings(True)

    log.info("Log file: %s", log_path)
    if removed:
        log.info("Removed %d old log file(s) from %s", removed, folder)
    return log_path


def cleanup_old_logs(folder: str, app_name: str, keep_days: int, max_total_mb: float) -> int:
    """Delete this app's old log files by age, then by total size. Returns the number deleted."""
    prefix = f"{app_name}_"
    entries = []
    for name in os.listdir(folder):
        if name.startswith(prefix) and ".log" in name:
            path = os.path.join(folder, name)
            try:
                info = os.stat(path)
            except OSError:
                continue
            entries.append((info.st_mtime, info.st_size, path))
    entries.sort()  # oldest first

    removed = 0
    cutoff = time.time() - keep_days * SECONDS_PER_DAY
    kept = []
    for mtime, size, path in entries:
        if mtime < cutoff and _remove(path):
            removed += 1
        else:
            kept.append((mtime, size, path))

    total = sum(size for _, size, _ in kept)
    limit = max_total_mb * BYTES_PER_MB
    for _, size, path in kept:
        if total <= limit:
            break
        if _remove(path):
            removed += 1
            total -= size
    return removed


def _remove(path: str) -> bool:
    try:
        os.remove(path)
        return True
    except OSError:
        return False  # still open by another process; it goes on a later run
