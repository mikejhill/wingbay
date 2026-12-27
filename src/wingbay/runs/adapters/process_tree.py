"""The Windows process tree: which processes a process started."""

from __future__ import annotations

import ctypes
import sys


class ProcessTree:
    """Find the processes a running winget started, such as an installer."""

    @staticmethod
    def descendants(pid: int) -> list[tuple[str, int]]:
        """Return ``(name, pid)`` for every descendant of ``pid``; empty off Windows."""
        if sys.platform != "win32":
            return []
        parents = ProcessTree._snapshot()
        found: list[tuple[str, int]] = []
        frontier = [pid]
        while frontier:
            parent = frontier.pop()
            for child, (ppid, name) in parents.items():
                if ppid == parent and child != parent and all(child != p for _, p in found):
                    found.append((name, child))
                    frontier.append(child)
        return found

    @staticmethod
    def ancestors(pid: int) -> list[int]:
        """The parent of ``pid``, its parent, and so on; empty off Windows."""
        if sys.platform != "win32":
            return []
        parents = ProcessTree._snapshot()
        found: list[int] = []
        while (entry := parents.get(pid)) is not None and entry[0] not in {0, pid, *found}:
            pid = entry[0]
            found.append(pid)
        return found

    @staticmethod
    def pids() -> list[int]:
        """Every process id; empty off Windows."""
        return list(ProcessTree._snapshot()) if sys.platform == "win32" else []

    @staticmethod
    def _snapshot() -> dict[int, tuple[int, str]]:
        """Map every process id to its parent id and executable name."""

        class Entry(ctypes.Structure):
            _fields_ = (
                ("dwSize", ctypes.c_uint32),
                ("cntUsage", ctypes.c_uint32),
                ("th32ProcessID", ctypes.c_uint32),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", ctypes.c_uint32),
                ("cntThreads", ctypes.c_uint32),
                ("th32ParentProcessID", ctypes.c_uint32),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", ctypes.c_uint32),
                ("szExeFile", ctypes.c_wchar * 260),
            )

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]  # only on Windows
        kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        result: dict[int, tuple[int, str]] = {}
        if not snapshot or snapshot == ctypes.c_void_p(-1).value:
            return result
        try:
            entry = Entry()
            entry.dwSize = ctypes.sizeof(Entry)
            more = kernel32.Process32FirstW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
            while more:
                result[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), entry.szExeFile)
                more = kernel32.Process32NextW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(snapshot))
        return result
