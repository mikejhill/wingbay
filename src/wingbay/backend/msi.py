"""Whether Windows Installer is busy with another installation (ADR-0021)."""

from __future__ import annotations

import ctypes
import logging
import sys
from typing import Final

logger = logging.getLogger(__name__)

# Windows Installer holds this mutex while an installation runs.
MUTEX: Final = "Global\\_MSIExecute"
SYNCHRONIZE: Final = 0x00100000
BUSY: Final = "Windows Installer is running another installation"


class WindowsInstallerGate:
    """InstallerGate over Windows Installer's execute mutex."""

    def busy(self) -> str | None:
        """What keeps Windows Installer busy, or None when it is free (and off Windows)."""
        if sys.platform != "win32":
            return None
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenMutexW(SYNCHRONIZE, False, MUTEX)  # noqa: FBT003 - Win32 BOOL
        if not handle:
            return None
        kernel32.CloseHandle(handle)
        return BUSY
