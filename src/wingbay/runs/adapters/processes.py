"""Find programs running from a portable package's WinGet folder (read-only)."""

from __future__ import annotations

import ctypes
import glob
import logging
import os
import sys
from pathlib import Path
from typing import Final

from wingbay.runs.adapters.process_tree import ProcessTree

logger = logging.getLogger(__name__)

# PROCESS_QUERY_LIMITED_INFORMATION: enough to read an image path, even of
# another user's process, without the right to change it.
QUERY_LIMITED: Final = 0x1000
PATH_CHARACTERS: Final = 32_768
# WinGet's folder of command links to portable programs.
LINKS: Final = os.path.normcase(str(Path("microsoft", "winget", "links"))) + os.sep


class PortableProcesses:
    """WinGet keeps each portable package in ``WinGet/Packages/<id>_<source>``.

    A program running from that folder makes an upgrade or uninstall fail
    part-way (WinGet cannot remove files in use), so the plan checks first.
    Nothing is ever ended: this only reads process image paths.
    """

    def __init__(self, roots: list[Path] | None = None) -> None:
        self._roots = roots if roots is not None else self.default_roots()

    @staticmethod
    def default_roots() -> list[Path]:
        """Where WinGet puts portable packages for the user and for the machine."""
        roots: list[Path] = []
        for variable, tail in (
            ("LOCALAPPDATA", ("Microsoft", "WinGet", "Packages")),
            ("ProgramFiles", ("WinGet", "Packages")),
            ("ProgramFiles(x86)", ("WinGet", "Packages")),
        ):
            if (value := os.environ.get(variable)) is not None and value:
                roots.append(Path(value, *tail))
        return roots

    def folders(self, package_id: str) -> list[Path]:
        """The package's WinGet folders that exist."""
        found: list[Path] = []
        for root in self._roots:
            try:
                found.extend(p for p in root.glob(f"{glob.escape(package_id)}_*") if p.is_dir())
            except OSError:
                continue
        return found

    def running(self, package_id: str) -> list[str]:
        """Executable names running from the package's folder; empty when none."""
        folders = [os.path.normcase(str(f)) + os.sep for f in self.folders(package_id)]
        if not folders:
            return []
        names: list[str] = []
        for path in self.images():
            low = os.path.normcase(path)
            if LINKS in low:
                # Started through WinGet's command link: follow it to the package folder.
                low = os.path.normcase(os.path.realpath(path))
            if any(low.startswith(folder) for folder in folders):
                name = Path(path).name
                if name not in names:
                    names.append(name)
        return names

    @staticmethod
    def images() -> list[str]:
        """The full image path of every process this user may query; empty off Windows."""
        return [path for _pid, path in PortableProcesses.processes()]

    @staticmethod
    def processes() -> list[tuple[int, str]]:
        """``(pid, image path)`` of every process this user may query; empty off Windows."""
        if sys.platform != "win32":
            return []
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]  # only on Windows
        kernel32.OpenProcess.restype = ctypes.c_void_p
        found: list[tuple[int, str]] = []
        buffer = ctypes.create_unicode_buffer(PATH_CHARACTERS)
        for pid in ProcessTree.pids():
            handle = kernel32.OpenProcess(QUERY_LIMITED, False, pid)  # noqa: FBT003 - Win32 BOOL
            if not handle:
                continue
            try:
                size = ctypes.c_uint32(PATH_CHARACTERS)
                if kernel32.QueryFullProcessImageNameW(
                    ctypes.c_void_p(handle), 0, buffer, ctypes.byref(size)
                ):
                    found.append((pid, buffer.value))
            finally:
                kernel32.CloseHandle(ctypes.c_void_p(handle))
        return found
