"""WinGet's pins: read from its pin store, changed with ``winget pin``.

WinGet keeps pins per user in ``pinning.db``, a SQLite file in the App
Installer package's LocalState folder. Neither the Microsoft.WinGet.Client
module nor the COM API exposes pins, and ``winget pin list`` prints a table
whose columns run together. The store has a versioned schema, so it is read
directly, read-only, and only when its version and columns are the ones
known here. Changes always go through ``winget pin add`` and
``winget pin remove`` with validated arguments, unelevated.
"""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from wingbay.backend.winget import OutputDecoder
from wingbay.core.commands import WingetCommand
from wingbay.core.pins import Pin, PinKind, PinOutcome
from wingbay.exceptions import PinError
from wingbay.models import DisplayText, ExitCodes, Package

logger = logging.getLogger(__name__)

APP_INSTALLER: Final = "Microsoft.DesktopAppInstaller_8wekyb3d8bbwe"
SCHEMA_MAJOR: Final = "1"
PIN_COLUMNS: Final = ("package_id", "source_id", "type", "version")
# PinType in WinGet's Pin.h: Unknown, PinnedByManifest, Pinning, Gating, Blocking.
KINDS: Final = {1: PinKind.PINNING, 2: PinKind.PINNING, 3: PinKind.GATING, 4: PinKind.BLOCKING}
# Source identifiers in the store, and the names ``--source`` takes.
SOURCE_NAMES: Final = {
    "Microsoft.Winget.Source_8wekyb3d8bbwe": "winget",
    "StoreEdgeFD": "msstore",
}
INSTALLED_SOURCES: Final = ("*PredefinedInstalledSource", "")
PIN_TIMEOUT: Final = 120.0


class PinDatabase:
    """Read the pins WinGet stores for this user."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or self.default_path()

    @staticmethod
    def default_path() -> Path:
        """``pinning.db`` in the App Installer package's LocalState folder."""
        local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local) / "Packages" / APP_INSTALLER / "LocalState" / "pinning.db"

    def read(self) -> list[Pin]:
        """Return every pin; no store yet means no pins.

        Raises:
            PinError: If the store cannot be read or has an unknown layout.
        """
        if not self._path.is_file():
            return []
        try:
            with sqlite3.connect(f"{self._path.as_uri()}?mode=ro", uri=True, timeout=5) as db:
                self._check(db)
                rows = db.execute("SELECT package_id, source_id, type, version FROM pin").fetchall()
        except sqlite3.Error as err:
            msg = f"Cannot read WinGet's pins: {err}"
            raise PinError(msg) from err
        return [pin for row in rows if (pin := self.pin(row)) is not None]

    @staticmethod
    def pin(row: Sequence[object]) -> Pin | None:
        """Turn one row into a pin; None for rows WinGBay does not show."""
        package_id, source_id, kind, version = row
        if not isinstance(package_id, str) or not isinstance(kind, int):
            return None
        found = KINDS.get(kind)
        if found is None:
            return None
        source_text = source_id if isinstance(source_id, str) else ""
        if source_text in INSTALLED_SOURCES:
            source = None
        else:
            source = SOURCE_NAMES.get(source_text, source_text)
        return Pin(package_id, found, source, version if isinstance(version, str) else "")

    @staticmethod
    def _check(db: sqlite3.Connection) -> None:
        """Refuse a store whose schema version or columns are not the known ones."""
        major = db.execute("SELECT value FROM metadata WHERE name = 'majorVersion'").fetchone()
        columns = tuple(row[1] for row in db.execute("PRAGMA table_info(pin)"))
        if major is None or str(major[0]) != SCHEMA_MAJOR or columns != PIN_COLUMNS:
            msg = (
                "WinGet's pin store has a layout WinGBay does not know "
                f"(schema {major[0] if major else 'missing'}, columns {', '.join(columns)}). "
                "Use 'winget pin list' to see pins."
            )
            raise PinError(msg)


class WingetPins:
    """PinStore adapter: the pin store for reading, ``winget pin`` for changes."""

    def __init__(
        self, database: PinDatabase | None = None, executable: Sequence[str] | None = None
    ) -> None:
        self._database = database or PinDatabase()
        self._executable = list(executable) if executable is not None else None

    def pins(self) -> list[Pin]:
        """Return every pin."""
        return self._database.read()

    def add(self, package: Package, kind: PinKind, version: str | None) -> PinOutcome:
        """Pin ``package`` with ``winget pin add``."""
        return self._run(package.id, WingetCommand.pin_add(package, kind, version))

    def remove(self, pin: Pin) -> PinOutcome:
        """Remove ``pin`` with ``winget pin remove``."""
        return self._run(pin.package_id, WingetCommand.pin_remove(pin.package_id, pin.source))

    def _run(self, package_id: str, args: list[str]) -> PinOutcome:
        prefix = self._executable
        if prefix is None:
            found = shutil.which("winget")
            if found is None:
                return PinOutcome(package_id, ok=False, message="winget.exe was not found on PATH")
            prefix = [found]
        command = [*prefix, *args[1:], "--accept-source-agreements", "--disable-interactivity"]
        try:
            done = subprocess.run(  # noqa: S603 - validated arguments, no shell
                command,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=PIN_TIMEOUT,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired) as err:
            return PinOutcome(package_id, ok=False, message=f"winget pin failed: {err}")
        lines = [
            DisplayText.clean(line).strip()
            for line in OutputDecoder.decode(done.stdout + done.stderr).splitlines()
        ]
        said = [line for line in lines if len(line) > 1 and not set(line) <= set("-\\|/ ")]
        if done.returncode == 0:
            return PinOutcome(package_id, ok=True, message=said[-1] if said else "")
        detail = said[-1] if said else ExitCodes.describe(done.returncode)
        logger.info("winget pin for %s failed: %s", package_id, " / ".join(said))
        return PinOutcome(package_id, ok=False, message=detail)
