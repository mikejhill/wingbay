"""Run a frozen plan serially, routing admin items to the broker when it is ready."""

from __future__ import annotations

import logging

from wingbay.core.commands import WingetCommand
from wingbay.core.ports import (
    BrokerGateway,
    BrokerSession,
    BrokerState,
    CancelToken,
    NullJournal,
    PackageRunner,
    Progress,
    ProgressSink,
    RunJournal,
)
from wingbay.exceptions import AppError, BrokerError
from wingbay.models import (
    DisplayText,
    ItemResult,
    ItemStatus,
    Plan,
    PlanItem,
    RunSummary,
)

logger = logging.getLogger(__name__)


class Executor:
    """Run plan items one at a time, in plan order.

    With the broker ready and admin items in the plan, the broker starts once
    at the beginning of the run (one UAC prompt) so the rest of the run is
    unattended. Without it, admin items run through the runner and each
    installer shows its own prompt.
    """

    def __init__(self, runner: PackageRunner, broker: BrokerGateway | None = None) -> None:
        self._runner = runner
        self._broker = broker

    def run(
        self,
        plan: Plan,
        progress: ProgressSink,
        cancel: CancelToken,
        journal: RunJournal | None = None,
    ) -> RunSummary:
        """Run every item of ``plan`` and return the summary.

        Cancelling stops the queue after the current item; a running
        installer is never killed. Remaining items are marked skipped.
        The journal, when given, keeps a log of the run and of each item.
        """
        log = journal or NullJournal()
        summary = RunSummary(plan, log_dir=log.folder)
        log.begin(plan)
        report = self._journaled(progress, log)
        opened = self._open_broker(plan, summary)
        session = opened
        try:
            for item in plan.items:
                log.started(item, WingetCommand.text(item))
                if (path := log.item_log(item.seq)) is not None:
                    summary.item_logs[item.seq] = path
                if cancel.is_cancelled:
                    summary.cancelled = True
                    self._finish(summary, report, log, item, self._skipped(item))
                    continue
                if item.decision.blocked:
                    self._finish(summary, report, log, item, self._unrunnable(item))
                    continue
                report(Progress(item.seq, ItemStatus.RUNNING))
                result, session = self._run_one(item, session, summary, report, log)
                self._finish(summary, report, log, item, result)
        finally:
            if opened is not None:
                opened.close()
            log.end(summary)
        return summary

    # Internals

    def _open_broker(self, plan: Plan, summary: RunSummary) -> BrokerSession | None:
        """Start the broker when the plan has admin items and it is ready."""
        if self._broker is None or not plan.admin_items:
            return None
        if self._broker.state() is not BrokerState.READY:
            return None
        try:
            return self._broker.open(plan.admin_items)
        except BrokerError as err:
            logger.warning("Broker unavailable: %s", err)
            summary.warnings.append(f"Broker unavailable ({err}); admin items prompt one by one.")
            return None

    def _run_one(
        self,
        item: PlanItem,
        session: BrokerSession | None,
        summary: RunSummary,
        progress: ProgressSink,
        log: RunJournal,
    ) -> tuple[ItemResult, BrokerSession | None]:
        """Run one item and return its result and the session to keep using."""
        try:
            if session is not None and item.decision.is_admin and session.accepts(item.seq):
                return session.run(item.seq, progress), session
            return self._runner.run(item, progress, log.installer_log(item.seq)), session
        except BrokerError as err:
            logger.warning("Broker failed on item %d: %s", item.seq, err)
            summary.warnings.append(f"Broker stopped ({err}); later admin items prompt one by one.")
            return self._failed(item, err), None
        except AppError as err:
            logger.warning("Item %d failed: %s", item.seq, err)
            return self._failed(item, err), session

    @staticmethod
    def _journaled(progress: ProgressSink, log: RunJournal) -> ProgressSink:
        """Return a sink that also writes output and status details to the journal."""

        def report(event: Progress) -> None:
            if event.output:
                log.line(event.seq, event.output)
            elif event.detail and not event.status.is_final:
                log.line(event.seq, f"{event.status}: {event.detail}")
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
    def _skipped(item: PlanItem) -> ItemResult:
        """Result for an item the user cancelled before it started."""
        return ItemResult(item.seq, ItemStatus.SKIPPED, message="cancelled before start")

    @staticmethod
    def _unrunnable(item: PlanItem) -> ItemResult:
        """Result for an item WinGet has no installer for on this PC."""
        return ItemResult(
            item.seq,
            ItemStatus.SKIPPED,
            message="no installer applies to this PC (scope, architecture, or type); nothing ran",
        )

    @staticmethod
    def _failed(item: PlanItem, err: AppError) -> ItemResult:
        """Result for an item whose run raised an expected error."""
        return ItemResult(item.seq, ItemStatus.FAILED, message=DisplayText.clean(str(err)))
