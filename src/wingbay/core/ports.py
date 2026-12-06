"""Ports the core needs from the outside world: catalog, runner, broker, clock."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from wingbay.models import (
    Action,
    InstallerFacts,
    ItemResult,
    ItemStatus,
    Package,
    PlanItem,
)


@dataclass(frozen=True, slots=True)
class Progress:
    """A progress event for one plan item."""

    seq: int
    status: ItemStatus
    detail: str = ""


type ProgressSink = Callable[[Progress], None]


class PackageCatalog(Protocol):
    """Read packages and elevation facts from WinGet."""

    def installed(self) -> list[Package]:
        """Return every installed package, with available upgrades filled in."""
        ...

    def search(self, query: str) -> list[Package]:
        """Return catalog packages matching ``query``."""
        ...

    def facts(self, action: Action, packages: Sequence[Package]) -> dict[str, InstallerFacts]:
        """Return elevation facts for ``packages``, keyed by package id."""
        ...


class PackageRunner(Protocol):
    """Run one plan item without elevation."""

    def run(self, item: PlanItem, progress: ProgressSink) -> ItemResult:
        """Run ``item`` to completion and return its result."""
        ...


class BrokerState(StrEnum):
    """Whether the optional broker can run admin items."""

    NOT_INSTALLED = "not installed"
    READY = "ready"
    HASH_MISMATCH = "hash mismatch"
    UNSUPPORTED = "unsupported on this system"


class BrokerSession(Protocol):
    """An elevated broker holding one frozen plan of admin items."""

    def accepts(self, seq: int) -> bool:
        """True when ``seq`` is in the frozen plan the broker accepted."""
        ...

    def run(self, seq: int, progress: ProgressSink) -> ItemResult:
        """Run the frozen item ``seq`` and return its result."""
        ...

    def close(self) -> None:
        """Close the pipe so the broker exits; safe to call twice."""
        ...


class BrokerGateway(Protocol):
    """Start the optional elevated broker for a run."""

    def state(self) -> BrokerState:
        """Return whether the broker is installed and trusted."""
        ...

    def can_run(self, item: PlanItem) -> bool:
        """True when the broker's rules allow ``item`` (source and argument checks)."""
        ...

    def open(self, items: Sequence[PlanItem]) -> BrokerSession:
        """Launch the broker (one UAC prompt) and freeze the eligible ``items``.

        Items the broker may not run (ids or sources outside its rules) are
        left out of the frozen plan; the session does not accept them.

        Raises:
            BrokerError: If the broker cannot be launched or trusted.
        """
        ...


class CancelToken:
    """Cooperative cancellation: the executor stops after the current item."""

    def __init__(self) -> None:
        self._cancelled = False

    def cancel(self) -> None:
        """Ask the run to stop after the current item."""
        self._cancelled = True

    @property
    def is_cancelled(self) -> bool:
        """True once cancellation was requested."""
        return self._cancelled
