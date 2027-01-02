"""Run a frozen plan serially, routing admin items to the broker when it is ready."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import ClassVar, Final

from wingbay.packages import Action
from wingbay.planning import Plan, PlanItem, RouteReason, WingetCommand
from wingbay.runs.core.confirmation import Confirmation
from wingbay.runs.core.errors import BrokerError, BrokerLostError, RunDeclinedError
from wingbay.runs.core.models import (
    CancelToken,
    Echo,
    ItemResult,
    ItemStatus,
    Progress,
    ProgressSink,
    RunSummary,
)
from wingbay.runs.core.ports import (
    BrokerGateway,
    BrokerProblem,
    BrokerRecovery,
    BrokerSession,
    BrokerState,
    InstallerGate,
    NullJournal,
    PackageProcesses,
    PackageRunner,
    RunJournal,
)
from wingbay.shared import AppError, DisplayText

logger = logging.getLogger(__name__)

# Asks whether to run without the broker; False goes back and runs nothing.
type BrokerFallback = Callable[[BrokerProblem], bool]
# Asks what to do when the broker stopped during a run, given how many admin items have
# not run; without an answer the run stops, so admin items never run unelevated unasked.
type BrokerLost = Callable[[BrokerProblem, int], BrokerRecovery]

STOPPED: Final = "not run: the broker stopped and the run was stopped"
WAITING: Final = "Waiting for another installation to finish ({holder}); s skips this step"
WAIT_SKIPPED: Final = "skipped while another installation was running; nothing ran"
NO_INSTALLER: Final = "no installer applies to this PC (scope, architecture, or type); nothing ran"
UPGRADE_DENIED: Final = (
    "the publisher does not let WinGet upgrade this version; nothing ran. Use the publisher's "
    "own updater, or pin the package (p)"
)
RETRYING: Final = "Another installation was running, so nothing changed; trying again"
BUSY_BROKERED: Final = "; another installation was running, so nothing changed: run it again"
# Windows Installer's "another installation is already in progress": nothing ran.
BUSY_CODE: Final = 1618
BUSY_RETRIES: Final = 2
POLL_SECONDS: Final = 2.0
# While waiting, say so again this often.
WAIT_NOTE_EVERY: Final = 15


@dataclass(frozen=True, slots=True)
class RunningCheck:
    """Find upgrades and uninstalls of portable packages whose programs are running.

    WinGet cannot remove files in use: such a step fails part-way and can leave
    the old version incomplete. Review warns, and the run skips the step if the
    program still runs when its turn comes. Nothing is ever ended.
    """

    processes: PackageProcesses | None
    ACTIONS: ClassVar[frozenset[Action]] = frozenset({Action.UPGRADE, Action.UNINSTALL})

    def running(self, item: PlanItem) -> list[str]:
        """Programs running from ``item``'s package folder; empty when none or unchecked."""
        if self.processes is None or item.action not in self.ACTIONS:
            return []
        try:
            return self.processes.running(item.package.id)
        except OSError as err:
            logger.info("Cannot check what runs from %s: %s", item.package.id, err)
            return []

    def noted(self, plan: Plan) -> tuple[Plan, list[str]]:
        """``plan`` with a note on each such step, and a warning for each for Review."""
        items: list[PlanItem] = []
        warnings: list[str] = []
        for item in plan.items:
            names = self.running(item)
            if not names:
                items.append(item)
                continue
            shown = ", ".join(DisplayText.cell(n, limit=60) for n in names[:3])
            verb = "is" if len(names) == 1 else "are"
            note = f"{shown} {verb} running from its folder; close it first"
            items.append(replace(item, note=note if item.note is None else f"{item.note}; {note}"))
            warnings.append(
                f"Close {shown} before the run: it runs from "
                f"{DisplayText.cell(item.package.name, limit=60)}'s folder, so WinGet cannot "
                "replace its files. If it is still running, that step is skipped."
            )
        return Plan(tuple(items)), warnings

    def skip(self, item: PlanItem) -> ItemResult | None:
        """A skip when the program still runs at the step's turn."""
        names = self.running(item)
        if not names:
            return None
        shown = ", ".join(DisplayText.cell(n, limit=60) for n in names[:3])
        return ItemResult(
            item.seq,
            ItemStatus.SKIPPED,
            message=f"not run: close {shown} first; it runs from the package folder, and "
            "WinGet cannot replace files in use",
        )


@dataclass(slots=True)
class RunBroker:
    """The broker during one run: its sessions, the admin items it froze, and its loss."""

    session: BrokerSession | None
    # Admin items the broker froze that have not run yet.
    waiting: set[int]
    sessions: list[BrokerSession]
    # Why the broker stopped, until the user decides what to do about it.
    lost: BrokerProblem | None = None
    one_by_one: bool = False
    stopped: bool = False


@dataclass(frozen=True, slots=True)
class OpenedBroker:
    """The broker for one run: its session, or why the run goes on without one."""

    session: BrokerSession | None = None
    warning: str | None = None


class Executor:
    """Run plan items one at a time, in plan order.

    With the broker ready and admin items in the plan, the broker starts once
    at the beginning of the run (one UAC prompt) so the rest of the run is
    unattended. Without it, admin items run through the runner and each
    installer shows its own prompt.
    """

    def __init__(  # noqa: PLR0913 - each is one injectable part of the run
        self,
        runner: PackageRunner,
        broker: BrokerGateway | None = None,
        *,
        gate: InstallerGate | None = None,
        sleep: Callable[[float], None] = time.sleep,
        processes: PackageProcesses | None = None,
        confirmation: Confirmation | None = None,
    ) -> None:
        self._confirmation = confirmation or Confirmation()
        self._running = RunningCheck(processes)
        self._runner = runner
        self._broker = broker
        self._gate = gate
        self._sleep = sleep

    def run(  # noqa: PLR0913 - the parts of one run
        self,
        plan: Plan,
        progress: ProgressSink,
        cancel: CancelToken,
        journal: RunJournal | None = None,
        opened: OpenedBroker | None = None,
        *,
        lost: BrokerLost | None = None,
        log_opened: Callable[[str], None] | None = None,
    ) -> RunSummary:
        """Run every item of ``plan`` and return the summary.

        Cancelling stops the queue after the current item; interrupting also
        ends the current WinGet command. A running installer is never killed.
        Remaining items are marked skipped.
        The journal, when given, keeps a log of the run; ``log_opened`` gets its
        path before the first item starts.

        When the broker stops during the run, ``lost`` decides, before the next
        admin item it would have run, whether to restart it for the admin items
        that have not run, run them one by one, or stop. An item that had not
        started when the broker stopped runs after that choice; one that may
        have started is never run again.
        """
        log = journal or NullJournal()
        log.begin(plan)
        summary = RunSummary(plan, log_path=log.path)
        if log.path is not None and log_opened is not None:
            log_opened(log.path)
        report = self._journaled(progress, log)
        broker = opened or self.open_broker(plan)
        if broker.warning is not None:
            summary.warnings.append(broker.warning)
        session = broker.session
        state = RunBroker(
            session,
            {i.seq for i in plan.admin_items if session is not None and session.accepts(i.seq)},
            [session] if session is not None else [],
        )
        try:
            for item in plan.items:
                if cancel.is_cancelled or state.stopped:
                    summary.cancelled = summary.cancelled or cancel.is_cancelled
                    skipped = self._skipped(item) if cancel.is_cancelled else self._stopped(item)
                    self._finish(summary, report, log, item, skipped)
                    continue
                unmet = self._unmet(item, plan, summary) or self._running.skip(item)
                if unmet is not None:
                    self._finish(summary, report, log, item, unmet)
                    continue
                log.started(item, WingetCommand.text(item))
                if (path := log.item_log(item.seq)) is not None:
                    summary.item_logs[item.seq] = path
                if item.decision.blocked:
                    self._finish(summary, report, log, item, self._unrunnable(item))
                    continue
                result = self._run_item(item, state, summary=summary, report=report, log=log,
                                        cancel=cancel, lost=lost)  # fmt: skip
                state.waiting.discard(item.seq)
                result = self._confirmation.confirm(item, result, report, cancel)
                result = self._confirmation.after_failure(item, result)
                self._finish(summary, report, log, item, result)
        finally:
            for opened_session in state.sessions:
                opened_session.close()
            log.end(summary)
        return summary

    def open_broker(self, plan: Plan, fallback: BrokerFallback | None = None) -> OpenedBroker:
        """Start the broker when the plan has admin items and it is ready.

        When it does not start, ``fallback`` decides whether to run without it;
        without a ``fallback`` the run goes on.

        Raises:
            RunDeclinedError: If ``fallback`` says not to run.
        """
        if self._broker is None or not plan.admin_items:
            return OpenedBroker()
        if self._broker.state() is not BrokerState.READY:
            return OpenedBroker()
        try:
            return OpenedBroker(self._broker.open(plan.admin_items))
        except BrokerError as err:
            logger.warning("Broker unavailable: %s", err)
            if fallback is not None and not fallback(BrokerProblem(str(err))):
                msg = "Nothing ran: the broker did not start"
                raise RunDeclinedError(msg) from err
            return OpenedBroker(
                warning=f"Broker unavailable ({err}); admin items prompt one by one."
            )

    # Internals

    def _run_item(  # noqa: PLR0913 - the parts of one run
        self,
        item: PlanItem,
        state: RunBroker,
        *,
        summary: RunSummary,
        report: ProgressSink,
        log: RunJournal,
        cancel: CancelToken,
        lost: BrokerLost | None,
    ) -> ItemResult:
        """Run one item, deciding first what to do if the broker stopped before it."""
        while True:
            if state.lost is not None and item.seq in state.waiting:
                self._recover(state, item, summary=summary, lost=lost)
                if state.stopped:
                    return self._stopped(item)
            if (held := self._wait(item, report, cancel)) is not None:
                return held
            report(Progress(item.seq, ItemStatus.RUNNING))
            try:
                result = self._busy_retries(item, state, summary=summary, report=report, log=log,
                                            cancel=cancel)  # fmt: skip
            except BrokerLostError as err:
                logger.warning("Broker stopped on item %d: %s", item.seq, err)
                state.session = None
                state.lost = BrokerProblem(DisplayText.clean(str(err)))
                if err.started:
                    summary.warnings.append(f"Broker stopped during item {item.seq} ({err}).")
                    return self._failed(item, err)
                continue
            return result

    def _busy_retries(  # noqa: PLR0913 - the parts of one run
        self,
        item: PlanItem,
        state: RunBroker,
        *,
        summary: RunSummary,
        report: ProgressSink,
        log: RunJournal,
        cancel: CancelToken,
    ) -> ItemResult:
        """Run one item; if Windows Installer was busy (1618, nothing ran), wait and retry.

        The broker runs each item once, so a brokered item is not retried; its
        result says to run it again.
        """
        for attempt in range(BUSY_RETRIES + 1):
            result = self._run_one(item, state, summary=summary, progress=report, log=log,
                                   cancel=cancel)  # fmt: skip
            if not self._busy(result):
                return result
            if item.seq in summary.brokered:
                return replace(result, message=result.message + BUSY_BROKERED)
            if attempt == BUSY_RETRIES or cancel.is_cancelled:
                return result
            report(Progress(item.seq, ItemStatus.RUNNING, output=RETRYING))
            if (held := self._wait(item, report, cancel)) is not None:
                return held
        return result

    @staticmethod
    def _busy(result: ItemResult) -> bool:
        """True when Windows Installer refused to start because another installation ran."""
        return result.status is ItemStatus.FAILED and result.exit_code == BUSY_CODE

    def _wait(self, item: PlanItem, report: ProgressSink, cancel: CancelToken) -> ItemResult | None:
        """Wait while Windows Installer is busy; a result when the item will not run."""
        if self._gate is None:
            return None
        polls = 0
        while (holder := self._gate.busy()) is not None:
            if polls % WAIT_NOTE_EVERY == 0:
                note = WAITING.format(holder=holder)
                report(Progress(item.seq, ItemStatus.RUNNING, note, output=note))
            if cancel.take_skip():
                return ItemResult(item.seq, ItemStatus.SKIPPED, message=WAIT_SKIPPED)
            if cancel.is_cancelled:
                return self._skipped(item)
            self._sleep(POLL_SECONDS)
            polls += 1
        return None

    def _run_one(  # noqa: PLR0913 - the parts of one run
        self,
        item: PlanItem,
        state: RunBroker,
        *,
        summary: RunSummary,
        progress: ProgressSink,
        log: RunJournal,
        cancel: CancelToken,
    ) -> ItemResult:
        """Run one item through the broker when it holds the item, else through the runner.

        Raises:
            BrokerLostError: If the broker stopped; the caller decides what follows.
        """
        session = state.session
        try:
            if session is not None and item.decision.is_admin and session.accepts(item.seq):
                result = session.run(item.seq, progress, cancel)
                summary.brokered.add(item.seq)
                if result.installer_log is not None:
                    kept = log.keep_installer_log(item.seq, result.installer_log)
                    result = replace(result, installer_log=kept)
                return result
            path = log.installer_log(item.seq)
            return self._runner.run(item, progress, path, cancel)
        except BrokerLostError:
            raise
        except BrokerError as err:
            logger.warning("Broker failed on item %d: %s", item.seq, err)
            raise BrokerLostError(str(err), started=True) from err
        except AppError as err:
            logger.warning("Item %d failed: %s", item.seq, err)
            return self._failed(item, err)

    def _recover(
        self,
        state: RunBroker,
        item: PlanItem,
        *,
        summary: RunSummary,
        lost: BrokerLost | None,
    ) -> None:
        """Ask what to do now that the broker stopped, and do it; ask again if a restart fails."""
        problem = state.lost
        while problem is not None:
            choice = lost(problem, len(state.waiting)) if lost is not None else BrokerRecovery.STOP
            logger.warning("Broker stopped (%s); the user chose %s", problem.reason, choice)
            if choice is BrokerRecovery.STOP:
                summary.warnings.append(f"Broker stopped ({problem.reason}); the run was stopped.")
                state.stopped = True
                break
            if choice is BrokerRecovery.ONE_BY_ONE:
                summary.warnings.append(
                    f"Broker stopped ({problem.reason}); later admin items prompted one by one."
                )
                state.waiting.clear()
                break
            problem = self._restart(state, item, summary)
        state.lost = None

    def _restart(
        self, state: RunBroker, item: PlanItem, summary: RunSummary
    ) -> BrokerProblem | None:
        """Start the broker again for the admin items that have not run; the problem if it fails."""
        if self._broker is None:
            return BrokerProblem("the broker cannot start again")
        waiting = [i for i in summary.plan.admin_items if i.seq in state.waiting]
        try:
            session = self._broker.open(waiting)
        except BrokerError as err:
            logger.warning("Broker restart failed: %s", err)
            return BrokerProblem(DisplayText.clean(str(err)))
        state.sessions.append(session)
        state.session = session
        state.waiting = {i.seq for i in waiting if session.accepts(i.seq)}
        if item.seq not in state.waiting:
            return BrokerProblem("the restarted broker did not accept the next item")
        summary.warnings.append("Broker restarted for the admin items that had not run.")
        return None

    @staticmethod
    def _journaled(progress: ProgressSink, log: RunJournal) -> ProgressSink:
        """Return a sink that also writes output to the journal.

        A status detail is for the screen: the output line next to it says the same.
        """

        def report(event: Progress) -> None:
            if event.output:
                if event.echo is not Echo.SCREEN:
                    log.line(event.seq, event.output)
                if event.echo is Echo.LOG:
                    return
            progress(event)

        return report

    @staticmethod
    def _finish(
        summary: RunSummary,
        progress: ProgressSink,
        log: RunJournal,
        item: PlanItem,
        result: ItemResult,
    ) -> None:
        """Record a final result, log it, and report it."""
        summary.record(result)
        log.finished(item, result)
        progress(Progress(result.seq, result.status, result.message))

    @staticmethod
    def _unmet(item: PlanItem, plan: Plan, summary: RunSummary) -> ItemResult | None:
        """A skip when a dependency step this item needs did not succeed (ADR-0022)."""
        names = {i.seq: i.package.name for i in plan.items}
        for seq in item.needs:
            result = summary.results.get(seq)
            if result is not None and result.status is ItemStatus.SUCCEEDED:
                if not result.reboot_required:
                    continue
                why = "needs a restart first"
            elif result is None:
                why = "did not run"
            else:
                why = "failed" if result.status is ItemStatus.FAILED else "was skipped"
            message = f"not run: it needs {names.get(seq, f'step {seq}')}, which {why}"
            return ItemResult(item.seq, ItemStatus.SKIPPED, message=message)
        return None

    @staticmethod
    def _skipped(item: PlanItem) -> ItemResult:
        """Result for an item the user cancelled before it started."""
        return ItemResult(item.seq, ItemStatus.SKIPPED, message="cancelled before start")

    @staticmethod
    def _stopped(item: PlanItem) -> ItemResult:
        """Result for an item not run because the run stopped when the broker did."""
        return ItemResult(item.seq, ItemStatus.SKIPPED, message=STOPPED)

    @staticmethod
    def _unrunnable(item: PlanItem) -> ItemResult:
        """Result for an item Review already said would be skipped."""
        denied = item.decision.reason is RouteReason.UPGRADE_DENIED
        return ItemResult(
            item.seq, ItemStatus.SKIPPED, message=UPGRADE_DENIED if denied else NO_INSTALLER
        )

    @staticmethod
    def _failed(item: PlanItem, err: AppError) -> ItemResult:
        """Result for an item whose run raised an expected error."""
        return ItemResult(item.seq, ItemStatus.FAILED, message=DisplayText.clean(str(err)))
