"""Progress, results, and the summary of a run."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from wingbay.packages import Package
from wingbay.planning import Plan, PlanItem, Step


class ItemStatus(StrEnum):
    """Lifecycle state of one plan item during a run."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "done"
    FAILED = "failed"
    SKIPPED = "skipped"

    @property
    def is_final(self) -> bool:
        """True once the item will not change again."""
        return self in {ItemStatus.SUCCEEDED, ItemStatus.FAILED, ItemStatus.SKIPPED}


@dataclass(frozen=True, slots=True)
class ItemResult:
    """The outcome of one plan item."""

    seq: int
    status: ItemStatus
    exit_code: int | None = None
    message: str = ""
    reboot_required: bool = False
    # What WinGet or the installer printed, already sanitized; may be empty.
    output: str = ""
    # WinGet's diagnostic log for this item's winget run, when it was found.
    winget_log: str | None = None
    # The installer's own log, for installers that take a log path.
    installer_log: str | None = None
    # A failed upgrade removed the old version, so nothing is installed now.
    old_removed: bool = False

    def __post_init__(self) -> None:
        """Only final states are results."""
        if not self.status.is_final:
            msg = f"An item result needs a final status, got {self.status}"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class PinStepResult:
    """How one pin or unpin went, or that it is running.

    Pin changes run outside the plan: unpins before its first item and pins
    after its last, through WinGet's pin store and never the broker.
    """

    step: Step
    package: Package
    status: ItemStatus
    message: str = ""
    # What the pin is: its kind, and its range for a gating pin.
    detail: str = ""
    # The plain ``winget pin`` command for this change.
    command: str = ""


@dataclass(slots=True)
class RunSummary:
    """Accumulated results of one run."""

    plan: Plan
    results: dict[int, ItemResult] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    cancelled: bool = False
    # Where this run's logs are, when it kept any.
    log_dir: str | None = None
    # The log that holds each started item's lines, by sequence number.
    item_logs: dict[int, str] = field(default_factory=dict)
    # Every line the Run screen showed, timestamped, for the Summary screen.
    transcript: list[str] = field(default_factory=list)
    # Unpins that ran before the plan and pins that ran after it, in run order.
    pin_results: list[PinStepResult] = field(default_factory=list[PinStepResult])
    # Plan items that ran through the broker.
    brokered: set[int] = field(default_factory=set[int])

    def record(self, result: ItemResult) -> None:
        """Store the result for an item of the plan."""
        if result.seq not in {item.seq for item in self.plan.items}:
            msg = f"Result for unknown seq {result.seq}"
            raise ValueError(msg)
        self.results[result.seq] = result

    def count(self, status: ItemStatus) -> int:
        """Number of results with ``status``, pin changes included."""
        items = sum(1 for result in self.results.values() if result.status is status)
        return items + sum(1 for result in self.pin_results if result.status is status)

    @property
    def failed(self) -> tuple[PlanItem, ...]:
        """Plan items that failed, in plan order."""
        return tuple(
            item
            for item in self.plan.items
            if (result := self.results.get(item.seq)) is not None
            and result.status is ItemStatus.FAILED
        )

    @property
    def reboot_required(self) -> bool:
        """True when any item asked for a reboot."""
        return any(result.reboot_required for result in self.results.values())

    @property
    def all_succeeded(self) -> bool:
        """True when every item of the plan and every pin change succeeded."""
        items = len(self.results) == len(self.plan) and all(
            result.status is ItemStatus.SUCCEEDED for result in self.results.values()
        )
        return items and all(r.status is ItemStatus.SUCCEEDED for r in self.pin_results)


class Echo(StrEnum):
    """Where an output line goes: everywhere, the screen only, or the run log only."""

    ALL = "all"
    # A repeat the screen shows live but the log need not keep, such as a heartbeat.
    SCREEN = "screen"
    # Harmless WinGet noise: kept in the run log, left off the screen.
    LOG = "log"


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
