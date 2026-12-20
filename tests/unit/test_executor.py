"""Executor: serial runs, broker use, fallbacks, cancel, and failures."""

from __future__ import annotations

from collections.abc import Sequence

from tests.support.builders import ADMIN, USER, ProgressLog, item
from wingbay.core.executor import Executor
from wingbay.core.ports import BrokerProblem, BrokerState, CancelToken, ProgressSink
from wingbay.exceptions import BrokerError, CatalogError
from wingbay.models import ItemResult, ItemStatus, Plan, PlanItem


class RecordingRunner:
    """Runner that succeeds unless told to fail or raise."""

    def __init__(self, *, fail: set[int] | None = None, raise_on: set[int] | None = None) -> None:
        self.ran: list[int] = []
        self._fail = fail or set()
        self._raise = raise_on or set()
        self.cancel_after: CancelToken | None = None

    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,  # noqa: ARG002 - protocol signature
        installer_log: str | None = None,  # noqa: ARG002 - protocol signature
        cancel: CancelToken | None = None,  # noqa: ARG002 - protocol signature
    ) -> ItemResult:
        self.ran.append(item.seq)
        if self.cancel_after is not None:
            self.cancel_after.cancel()
        if item.seq in self._raise:
            msg = "bridge timed out"
            raise CatalogError(msg)
        status = ItemStatus.FAILED if item.seq in self._fail else ItemStatus.SUCCEEDED
        return ItemResult(item.seq, status)


class RecordingSession:
    """Broker session that accepts a fixed set of seqs."""

    def __init__(self, accepted: set[int], *, explode_on: int | None = None) -> None:
        self.accepted = accepted
        self.ran: list[int] = []
        self.closed = 0
        self._explode_on = explode_on

    def accepts(self, seq: int) -> bool:
        return seq in self.accepted

    def run(
        self,
        seq: int,
        progress: ProgressSink,  # noqa: ARG002 - protocol signature
        cancel: CancelToken | None = None,  # noqa: ARG002 - protocol signature
    ) -> ItemResult:
        if seq == self._explode_on:
            msg = "pipe broke"
            raise BrokerError(msg)
        self.ran.append(seq)
        return ItemResult(seq, ItemStatus.SUCCEEDED, reboot_required=True)

    def close(self) -> None:
        self.closed += 1


class RecordingGateway:
    """Gateway returning one session, or failing to open."""

    def __init__(
        self,
        session: RecordingSession | None = None,
        state: BrokerState = BrokerState.READY,
        *,
        fail_open: bool = False,
    ) -> None:
        self.session = session or RecordingSession(set())
        self._state = state
        self.opened: list[Sequence[PlanItem]] = []
        self._fail_open = fail_open

    def state(self) -> BrokerState:
        return self._state

    def problem(self) -> BrokerProblem | None:
        return None

    def can_run(self, item: PlanItem) -> bool:
        return self.session.accepts(item.seq)

    def open(self, items: Sequence[PlanItem]) -> RecordingSession:
        if self._fail_open:
            msg = "The UAC prompt was declined"
            raise BrokerError(msg)
        self.opened.append(items)
        return self.session


def plan_of(*items: PlanItem) -> Plan:
    return Plan(tuple(items))


def test_items_run_serially_in_plan_order(progress: ProgressLog) -> None:
    runner = RecordingRunner()

    summary = Executor(runner).run(plan_of(item(1), item(2), item(3)), progress, CancelToken())

    assert runner.ran == [1, 2, 3]
    assert summary.all_succeeded


def test_progress_reports_running_then_final_for_each_item(progress: ProgressLog) -> None:
    Executor(RecordingRunner()).run(plan_of(item(1)), progress, CancelToken())

    assert [e.status for e in progress.events] == [ItemStatus.RUNNING, ItemStatus.SUCCEEDED]


def test_admin_items_go_to_the_broker_once_opened(progress: ProgressLog) -> None:
    session = RecordingSession({2})
    gateway = RecordingGateway(session)
    runner = RecordingRunner()
    plan = plan_of(item(1), item(2, decision=ADMIN))

    summary = Executor(runner, gateway).run(plan, progress, CancelToken())

    assert (runner.ran, session.ran) == ([1], [2])
    assert len(gateway.opened) == 1, "the broker opens once per run"
    assert session.closed == 1
    assert summary.reboot_required


def test_no_broker_is_opened_without_admin_items(progress: ProgressLog) -> None:
    gateway = RecordingGateway()

    Executor(RecordingRunner(), gateway).run(
        plan_of(item(1, decision=USER)), progress, CancelToken()
    )

    assert gateway.opened == []


def test_broker_not_ready_means_admin_items_use_the_runner(progress: ProgressLog) -> None:
    gateway = RecordingGateway(state=BrokerState.NOT_INSTALLED)
    runner = RecordingRunner()

    Executor(runner, gateway).run(plan_of(item(1, decision=ADMIN)), progress, CancelToken())

    assert (gateway.opened, runner.ran) == ([], [1])


def test_items_the_broker_did_not_freeze_use_the_runner(progress: ProgressLog) -> None:
    session = RecordingSession(set())
    runner = RecordingRunner()

    Executor(runner, RecordingGateway(session)).run(
        plan_of(item(1, decision=ADMIN)), progress, CancelToken()
    )

    assert (session.ran, runner.ran) == ([], [1])


def test_a_declined_prompt_falls_back_with_a_warning(progress: ProgressLog) -> None:
    runner = RecordingRunner()

    summary = Executor(runner, RecordingGateway(fail_open=True)).run(
        plan_of(item(1, decision=ADMIN)), progress, CancelToken()
    )

    assert runner.ran == [1]
    assert any("Broker unavailable" in w for w in summary.warnings), summary.warnings


def test_a_broker_failure_fails_that_item_and_later_items_use_the_runner(
    progress: ProgressLog,
) -> None:
    session = RecordingSession({1, 2}, explode_on=1)
    runner = RecordingRunner()
    plan = plan_of(item(1, decision=ADMIN), item(2, decision=ADMIN))

    summary = Executor(runner, RecordingGateway(session)).run(plan, progress, CancelToken())

    assert summary.results[1].status is ItemStatus.FAILED
    assert runner.ran == [2]
    assert session.closed == 1
    assert any("Broker stopped" in w for w in summary.warnings)


def test_one_failure_does_not_stop_the_run(progress: ProgressLog) -> None:
    runner = RecordingRunner(fail={1}, raise_on={2})

    summary = Executor(runner).run(plan_of(item(1), item(2), item(3)), progress, CancelToken())

    assert runner.ran == [1, 2, 3]
    assert [i.seq for i in summary.failed] == [1, 2]
    assert "bridge timed out" in summary.results[2].message


def test_cancel_skips_the_rest_after_the_current_item(progress: ProgressLog) -> None:
    cancel = CancelToken()
    runner = RecordingRunner()
    runner.cancel_after = cancel

    summary = Executor(runner).run(plan_of(item(1), item(2), item(3)), progress, cancel)

    assert runner.ran == [1]
    assert summary.results[1].status is ItemStatus.SUCCEEDED
    assert [summary.results[s].status for s in (2, 3)] == [ItemStatus.SKIPPED] * 2
    assert summary.cancelled
