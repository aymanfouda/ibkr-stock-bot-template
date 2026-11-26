"""Project paths.

BASE_PATH is resolved once, as an absolute path, when the package is imported. Every file the bot
reads or writes (config, logs, state files) is resolved against it, so the bot behaves the same
whatever the current working directory is (a scheduler, a service manager or a double click).
"""

from __future__ import annotations

import os
import sys
from typing import Final


def _resolve_base_path() -> str:
    if getattr(sys, "frozen", False):
        # Bundled executable (for example PyInstaller): files live next to the executable.
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


BASE_PATH: Final[str] = _resolve_base_path()


def resolve(path: str) -> str:
    """Return ``path`` as an absolute, normalised path; relative paths start at BASE_PATH."""
    expanded = os.path.expanduser(path)
    if os.path.isabs(expanded):
        return os.path.normpath(expanded)
    return os.path.normpath(os.path.join(BASE_PATH, expanded))
