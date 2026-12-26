"""Ports the core needs from the outside world: catalog, runner, broker, clock."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from wingbay.core.pins import Pin, PinKind, PinOutcome
from wingbay.models import (
    Action,
    CatalogEntry,
    InstallerFacts,
    ItemResult,
    ItemStatus,
    Package,
    PackageDetails,
    Plan,
    PlanItem,
    RunSummary,
)


class Echo(StrEnum):
    """Where an output line goes: everywhere, the screen only, or the item log only."""

    ALL = "all"
    # A repeat the screen shows live but the logs need not keep, such as a heartbeat.
    SCREEN = "screen"
    # Harmless WinGet noise: kept in the item log, left off the screen and the run log.
    ITEM = "item"


@dataclass(frozen=True, slots=True)
class Progress:
    """A progress event for one plan item."""

    seq: int
    status: ItemStatus
    detail: str = ""
    # One line of output for the item's log; empty for a status change.
    output: str = ""
    echo: Echo = Echo.ALL


type ProgressSink = Callable[[Progress], None]


class PackageCatalog(Protocol):
    """Read packages and elevation facts from WinGet."""

    def installed(self) -> list[Package]:
        """Return every installed package, with available upgrades filled in."""

    def search(self, query: str) -> list[Package]:
        """Return packages matching ``query`` from local, pre-indexed sources (winget).

        Must be fast: ``available_version`` may be None, and ``versions`` fills it.
        """

    def search_remote(self, query: str) -> list[Package]:
        """Return packages matching ``query`` from network sources (msstore).

        Slower than ``search``; call it after showing the local results.
        ``available_version`` may be None.
        """

    def versions(self, packages: Sequence[Package]) -> dict[str, str]:
        """Return the version an install would get, keyed by package id.

        Packages the catalog cannot resolve are left out.
        """

    def details(self, package: Package) -> PackageDetails:
        """Return what ``package`` is, from its catalog manifest.

        Raises:
            CatalogError: If the catalog cannot be read.
        """

    def facts(self, action: Action, packages: Sequence[Package]) -> dict[str, InstallerFacts]:
        """Return elevation facts for ``packages``, keyed by package id."""


class DependencyReader(Protocol):
    """Read a package's dependencies from its manifest (ADR-0022)."""

    def read(
        self, package_id: str, version: str | None = None, source: str | None = None
    ) -> CatalogEntry | None:
        """What the catalog says about one version, or None when it cannot be read."""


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


class PinStore(Protocol):
    """Read and change WinGet's pins; pins belong to the user, never the broker."""

    def pins(self) -> list[Pin]:
        """Return every pin.

        Raises:
            PinError: If the pins cannot be read.
        """

    def add(self, package: Package, kind: PinKind, version: str | None) -> PinOutcome:
        """Pin ``package``, replacing any pin it has."""

    def remove(self, pin: Pin) -> PinOutcome:
        """Remove ``pin``."""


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
class BrokerAdmin:
    """Broker install, status, and removal, supplied by the composition root.

    Install and removal each show one UAC prompt and raise ``BrokerError``
    when it is declined or the step fails.
    """

    state: Callable[[], BrokerState]
    install: Callable[[], None]
    uninstall: Callable[[], None]


class Terminal(Protocol):
    """Where a command prints its lines and asks its questions."""

    def say(self, text: str, *, error: bool = False) -> None:
        """Print one line, on stderr when ``error``."""
        ...

    def ask(self, question: str) -> bool | None:
        """Ask a yes/no question that Enter answers with yes; None without a terminal."""
        ...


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


@dataclass(frozen=True, slots=True)
class RiskySetting:
    """A WinGet setting or policy that lets a WinGet flag skip a safety check.

    Wingbay and its broker never pass the flag, so the setting does not change
    what Wingbay runs; the user still hears about it once before a run.
    """

    # The setting or policy name, such as "LocalManifestFiles"; also the acknowledgement key.
    name: str
    # The flag it allows, such as "--manifest".
    flag: str
    # Part of a sentence: what the flag lets WinGet do.
    allows: str
    # A full sentence, which may hold a command on its own line.
    fix: str


class SettingsProbe(Protocol):
    """Read the WinGet settings and policies that weaken WinGet's own checks."""

    def risky(self) -> tuple[RiskySetting, ...]:
        """The risky settings and policies that are on now; empty when none or unreadable."""


class Acknowledgements(Protocol):
    """The risky settings the user has already been warned about and accepted."""

    def acknowledged(self) -> frozenset[str]:
        """Names the user accepted; empty when nothing is stored or it cannot be read."""

    def acknowledge(self, names: Iterable[str]) -> None:
        """Add ``names`` to the accepted ones.

        Raises:
            OSError: If the record cannot be written.
        """

    def clear(self) -> None:
        """Forget every acknowledgement, so each warning shows again.

        Raises:
            OSError: If the record cannot be removed.
        """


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


class CancelToken:
    """Cooperative cancellation: stop after the current item, or end its WinGet now."""

    def __init__(self) -> None:
        self._cancelled = False
        self._interrupted = False
        self._skip = False

    def skip(self) -> None:
        """Ask the run to skip the step that is waiting to start."""
        self._skip = True

    def take_skip(self) -> bool:
        """True once after :meth:`skip`."""
        skip, self._skip = self._skip, False
        return skip

    def cancel(self) -> None:
        """Ask the run to stop after the current item."""
        self._cancelled = True

    def interrupt(self) -> None:
        """Ask the run to end the current WinGet command too, and start nothing else."""
        self._cancelled = True
        self._interrupted = True

    @property
    def is_interrupted(self) -> bool:
        """True once the current WinGet command should end."""
        return self._interrupted

    @property
    def is_cancelled(self) -> bool:
        """True once cancellation was requested."""
        return self._cancelled


class PackageProcesses(Protocol):
    """Programs running from a package's own WinGet folder, as portable packages have."""

    def running(self, package_id: str) -> list[str]:
        """Executable names running from ``package_id``'s WinGet package folder.

        Empty when the package has no such folder (it is not portable) or
        nothing runs from it.
        """
