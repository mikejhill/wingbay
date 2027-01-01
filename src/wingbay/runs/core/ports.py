"""Ports a run needs: the runner, the journal, the broker, and the installer checks."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from wingbay.packages import InstallerScope
from wingbay.planning import Plan, PlanItem
from wingbay.runs.core.models import CancelToken, ItemResult, ProgressSink, RunSummary


class PackageRunner(Protocol):
    """Run one plan item without elevation."""

    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,
        installer_log: str | None = None,
        cancel: CancelToken | None = None,
    ) -> ItemResult:
        """Run ``item`` to completion, or until interrupted, and return its result.

        Args:
            item: The plan item.
            progress: Receives status changes and output lines.
            installer_log: Where an installer that takes a log path should write it.
            cancel: Ends WinGet early once interrupted. An installer that already
                started is never killed.
        """


class RunJournal(Protocol):
    """Keep a log of one run: a run log plus one log per item."""

    @property
    def folder(self) -> str | None:
        """The folder holding this run's logs, if any."""

    def begin(self, plan: Plan) -> None:
        """Start the run log with the plan."""

    def started(self, item: PlanItem, command: str) -> None:
        """Note that ``item`` started, with the equivalent winget command."""

    def line(self, seq: int, text: str, *, run: bool = True) -> None:
        """Add one line of output for item ``seq``; ``run`` also adds it to the run log."""

    def installer_log(self, seq: int) -> str | None:
        """Where the installer should write its log for item ``seq``, if anywhere."""

    def item_log(self, seq: int) -> str | None:
        """The log file for item ``seq``, once it started."""

    def keep_installer_log(self, seq: int, path: str) -> str:
        """Copy an installer log written elsewhere into the run folder; return where it is."""

    def finished(self, item: PlanItem, result: ItemResult) -> None:
        """Record the result of ``item``."""

    def end(self, summary: RunSummary) -> None:
        """Close the run log with the summary."""


class NullJournal:
    """A journal that keeps nothing."""

    @property
    def folder(self) -> str | None:
        """No folder."""
        return None

    def begin(self, plan: Plan) -> None:
        """Keep nothing."""

    def started(self, item: PlanItem, command: str) -> None:
        """Keep nothing."""

    def line(self, seq: int, text: str, *, run: bool = True) -> None:
        """Keep nothing."""

    def installer_log(self, seq: int) -> str | None:  # noqa: ARG002 - protocol signature
        """No installer log."""
        return None

    def item_log(self, seq: int) -> str | None:  # noqa: ARG002 - protocol signature
        """No item log."""
        return None

    def keep_installer_log(self, seq: int, path: str) -> str:  # noqa: ARG002 - protocol signature
        """Keep it where it is."""
        return path

    def finished(self, item: PlanItem, result: ItemResult) -> None:
        """Keep nothing."""

    def end(self, summary: RunSummary) -> None:
        """Keep nothing."""


class BrokerState(StrEnum):
    """Whether the optional broker can run admin items."""

    NOT_INSTALLED = "not installed"
    READY = "ready"
    HASH_MISMATCH = "hash mismatch"
    UNSUPPORTED = "unsupported on this system"


@dataclass(frozen=True, slots=True)
class BrokerProblem:
    """Why an installed broker cannot run a plan, and what the user can do about it."""

    # Part of a sentence, such as "the WinGet admin setting X is on".
    reason: str
    # A full sentence, which may hold a command on its own line; empty when there is none.
    fix: str = ""


class BrokerRecovery(StrEnum):
    """What to do when the broker stops during a run, before an item it would run."""

    # Start the broker again (one UAC prompt) for the admin items that have not run.
    RESTART = "restart"
    # Run the remaining admin items without it: each installer asks on its own.
    ONE_BY_ONE = "one by one"
    # Run nothing more.
    STOP = "stop"


class BrokerSession(Protocol):
    """An elevated broker holding one frozen plan of admin items."""

    def accepts(self, seq: int) -> bool:
        """True when ``seq`` is in the frozen plan the broker accepted."""

    def run(
        self, seq: int, progress: ProgressSink, cancel: CancelToken | None = None
    ) -> ItemResult:
        """Run the frozen item ``seq`` and return its result; stop waiting once interrupted."""

    def close(self) -> None:
        """Close the pipe so the broker exits; safe to call twice."""


class BrokerGateway(Protocol):
    """Start the optional elevated broker for a run."""

    def state(self) -> BrokerState:
        """Return whether the broker is installed and trusted."""

    def can_run(self, item: PlanItem) -> bool:
        """True when the broker's rules allow ``item`` (source and argument checks)."""

    def open(self, items: Sequence[PlanItem]) -> BrokerSession:
        """Launch the broker (one UAC prompt) and freeze the eligible ``items``.

        Items the broker may not run (ids or sources outside its rules) are
        left out of the frozen plan; the session does not accept them.

        Raises:
            BrokerError: If the broker cannot be launched or trusted.
        """


class InstallerGate(Protocol):
    """Whether Windows Installer is busy with another installation (ADR-0021)."""

    def busy(self) -> str | None:
        """What keeps it busy, in a few words, or None when it is free."""


class InstalledState(Protocol):
    """Whether one package is installed right now, read afresh on every call."""

    def is_installed(self, package_id: str) -> bool | None:
        """Whether ``package_id`` is installed, or None when that cannot be read."""

    def versions(self, package_id: str, scope: InstallerScope) -> tuple[str, ...] | None:
        """Every installed version of ``package_id`` in ``scope``, or None when unreadable.

        Programs can install versions side by side; an unknown scope reads every scope.
        """


class RestartState(Protocol):
    """Whether Windows waits for a restart to finish earlier changes."""

    def pending(self) -> bool:
        """True when a restart is pending; False when none is, or that cannot be read."""


class PackageProcesses(Protocol):
    """Programs running from a package's own WinGet folder, as portable packages have."""

    def running(self, package_id: str) -> list[str]:
        """Executable names running from ``package_id``'s WinGet package folder.

        Empty when the package has no such folder (it is not portable) or
        nothing runs from it.
        """
