"""CPU time a Windows process has used, for performance budgets."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TICKS_PER_SECOND = 10_000_000  # FILETIME counts 100 ns ticks


class ProcessCpu:
    """Read kernel plus user CPU seconds of a process by id."""

    @staticmethod
    def seconds(pid: int) -> float:
        """CPU seconds used so far by ``pid``.

        Raises:
            OSError: If the process cannot be opened or read.
        """
        if sys.platform != "win32":
            msg = "process CPU time is read through the Windows API"
            raise OSError(msg)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
        try:
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            ok = kernel32.GetProcessTimes(
                wintypes.HANDLE(handle),
                ctypes.byref(created),
                ctypes.byref(exited),
                ctypes.byref(kernel),
                ctypes.byref(user),
            )
            if not ok:
                raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
            return (ProcessCpu._ticks(kernel) + ProcessCpu._ticks(user)) / TICKS_PER_SECOND
        finally:
            kernel32.CloseHandle(wintypes.HANDLE(handle))

    @staticmethod
    def _ticks(value: wintypes.FILETIME) -> int:
        return (value.dwHighDateTime << 32) | value.dwLowDateTime
