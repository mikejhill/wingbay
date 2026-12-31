"""Whether Windows waits for a restart, read from the registry (read-only)."""

from __future__ import annotations

import logging
import sys
from typing import Final

logger = logging.getLogger(__name__)

CURRENT_VERSION: Final = "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\"
# Windows creates each key while a restart is pending and removes it afterwards.
# File renames waiting for a restart are left out: many programs queue them routinely.
KEYS: Final = (
    CURRENT_VERSION + "Component Based Servicing\\RebootPending",
    CURRENT_VERSION + "WindowsUpdate\\Auto Update\\RebootRequired",
)


class WindowsRestart:
    """RestartState over the keys Windows servicing and Windows Update keep."""

    def pending(self) -> bool:
        """True when either key exists; False otherwise, and off Windows."""
        return any(self._exists(key) for key in KEYS)

    @staticmethod
    def _exists(key: str) -> bool:
        if sys.platform != "win32":
            return False
        import winreg  # noqa: PLC0415 - exists only on Windows

        access = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, access):
                return True
        except FileNotFoundError:
            return False
        except OSError as err:
            logger.info("Cannot read %s: %s", key, err)
            return False
