"""History: one entry per step Wingbay ran, kept across runs (ADR-0019)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol

from wingbay.shared import DisplayText, ExitCodes

ROUTES: Final = {"user": "User", "admin": "Admin", "broker": "Broker", "pins": "Pin Store"}
MINUTE: Final = 60
COLUMNS: Final = ("Time", "Action", "Package", "Version", "Route", "Result", "Took")


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """One finished (or skipped) step of a run."""

    # When the step finished, ISO 8601 with the local offset.
    time: str
    # The step: "upgrade", "install", "uninstall", "pin", or "unpin".
    action: str
    package_id: str
    name: str
    # The version before the step, and the version it asked for, when known.
    from_version: str | None
    to_version: str | None
    # How it ran: "user", "admin" (its own UAC prompt), "broker", or "pins" (WinGet's pin store).
    route: str
    # The final status, such as "succeeded", "failed", or "skipped".
    status: str
    exit_code: int | None = None
    message: str = ""
    # How long the step ran, when it ran.
    seconds: float | None = None
    # The log that holds this step, while it is kept; None when the step has no lines in it.
    log: str | None = None
    # The run's log folder, in entries from 0.25.0 and older.
    run_folder: str | None = None
    # Which lines of ``log`` are this step's; None when the whole file is (0.22.1 and older).
    seq: int | None = None
    # The log of the step's whole run (ADR-0039).
    run_log: str | None = None

    @property
    def started(self) -> datetime | None:
        """``time`` as a datetime, or None when it does not parse."""
        try:
            return datetime.fromisoformat(self.time)
        except ValueError:
            return None

    def cells(self) -> tuple[str, ...]:
        """The entry as table cells, in :data:`COLUMNS` order."""
        when = self.started
        stamp = when.strftime("%Y-%m-%d %H:%M") if when is not None else self.time
        versions = [v for v in (self.from_version, self.to_version) if v is not None and v != ""]
        version = " → ".join(versions)
        result = self.status.capitalize()
        if self.status == "failed" and self.exit_code not in {None, 0}:
            result = f"Failed: {ExitCodes.describe(self.exit_code or 0)}"
        took = "" if self.seconds is None else self.duration(self.seconds)
        return (
            stamp,
            self.action.capitalize(),
            DisplayText.cell(f"{self.name} ({self.package_id})"),
            DisplayText.cell(version),
            ROUTES.get(self.route, self.route.capitalize()),
            DisplayText.cell(result),
            took,
        )

    @staticmethod
    def duration(seconds: float) -> str:
        """``seconds`` as ``42s`` or ``3m05s``."""
        whole = round(seconds)
        return f"{whole}s" if whole < MINUTE else f"{whole // MINUTE}m{whole % MINUTE:02d}s"

    def matches(self, text: str) -> bool:
        """True when every word of ``text`` is in the package, action, route, or result."""
        haystack = " ".join(
            (self.package_id, self.name, self.action, self.route, self.status, self.message)
        ).casefold()
        return all(word in haystack for word in text.casefold().split())


class HistoryStore(Protocol):
    """Where the history lives."""

    def append(self, entries: list[HistoryEntry]) -> None:
        """Add ``entries`` after the existing ones.

        Raises:
            OSError: If they cannot be written.
        """

    def entries(self) -> list[HistoryEntry]:
        """Every readable entry, oldest first; unreadable lines are skipped."""
