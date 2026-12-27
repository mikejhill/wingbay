"""Executor: serial runs, broker use, fallbacks, cancel, and failures."""

from __future__ import annotations

from collections.abc import Sequence
from typing import override

from tests.support.builders import ADMIN, USER, ProgressLog, item
from wingbay.core.executor import Executor
from wingbay.core.ports import (
    BrokerProblem,
    BrokerRecovery,
    BrokerState,
    CancelToken,
    NullJournal,
    ProgressSink,
)
from wingbay.exceptions import BrokerError, BrokerLostError
from wingbay.models import ItemResult, ItemStatus
from wingbay.packages import CatalogError
from wingbay.planning import Plan, PlanItem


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

    def __init__(
        self,
        accepted: set[int],
        *,
        explode_on: int | None = None,
        lost_before: int | None = None,
        lost_during: int | None = None,
    ) -> None:
        self.accepted = accepted
        self.ran: list[int] = []
        self.closed = 0
        self._explode_on = explode_on
        self._lost_before = lost_before
        self._lost_during = lost_during

    def accepts(self, seq: int) -> bool:
        return seq in self.accepted and seq not in self.ran and not self.closed

    def run(
        self,
        seq: int,
        progress: ProgressSink,  # noqa: ARG002 - protocol signature
        cancel: CancelToken | None = None,  # noqa: ARG002 - protocol signature
    ) -> ItemResult:
        if seq == self._explode_on:
            msg = "pipe broke"
            raise BrokerError(msg)
        if seq == self._lost_before:
            msg = "Broker error: idle timeout"
            raise BrokerLostError(msg, started=False)
        if seq == self._lost_during:
            self.ran.append(seq)
            msg = "The broker closed the pipe"
            raise BrokerLostError(msg, started=True)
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
        later: Sequence[RecordingSession | None] = (),
    ) -> None:
        self.session = session or RecordingSession(set())
        self._state = state
        self.opened: list[Sequence[PlanItem]] = []
        self._fail_open = fail_open
        # Sessions for later opens, in order; None means that UAC prompt is declined.
        self._later = list(later)

    def state(self) -> BrokerState:
        return self._state

    def can_run(self, item: PlanItem) -> bool:
        return self.session.accepts(item.seq)

    def open(self, items: Sequence[PlanItem]) -> RecordingSession:
        if self._fail_open:
            msg = "The UAC prompt was declined"
            raise BrokerError(msg)
        if self.opened and self._later:
            later = self._later.pop(0)
            if later is None:
                msg = "The UAC prompt was declined"
                raise BrokerError(msg)
            self.session = later
            later.accepted &= {i.seq for i in items}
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


def test_a_broker_failure_fails_that_item_and_later_items_wait_for_a_choice(
    progress: ProgressLog,
) -> None:
    session = RecordingSession({1, 2}, explode_on=1)
    runner = RecordingRunner()
    plan = plan_of(item(1, decision=ADMIN), item(2, decision=ADMIN))
    asked: list[int] = []

    def one_by_one(_problem: BrokerProblem, steps: int) -> BrokerRecovery:
        asked.append(steps)
        return BrokerRecovery.ONE_BY_ONE

    summary = Executor(runner, RecordingGateway(session)).run(
        plan, progress, CancelToken(), lost=one_by_one
    )

    assert summary.results[1].status is ItemStatus.FAILED
    assert asked == [1], "asked once, before item 2, with one admin item left"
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


# The broker stopping during a run (ADR-0021)


class Clock:
    """A clock the runner moves forward, so a long item takes no real time."""

    def __init__(self) -> None:
        self.now = 0.0


class SlowRunner(RecordingRunner):
    """A runner whose items take ``seconds`` on the injected clock."""

    def __init__(self, clock: Clock, seconds: float) -> None:
        super().__init__()
        self._clock = clock
        self._seconds = seconds

    @override
    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,
        installer_log: str | None = None,
        cancel: CancelToken | None = None,
    ) -> ItemResult:
        self._clock.now += self._seconds
        return super().run(item, progress, installer_log, cancel)


class Answers:
    """Answers to the broker-stopped question, in order, and what was asked."""

    def __init__(self, *answers: BrokerRecovery) -> None:
        self._answers = list(answers)
        self.asked: list[tuple[str, int]] = []

    def __call__(self, problem: BrokerProblem, steps: int) -> BrokerRecovery:
        self.asked.append((problem.reason, steps))
        return self._answers.pop(0)


def test_a_long_user_item_between_admin_items_keeps_the_broker(progress: ProgressLog) -> None:
    clock = Clock()
    session = RecordingSession({1, 3})
    gateway = RecordingGateway(session)
    runner = SlowRunner(clock, seconds=178.0)
    plan = plan_of(item(1, decision=ADMIN), item(2, decision=USER), item(3, decision=ADMIN))

    summary = Executor(runner, gateway).run(plan, progress, CancelToken())

    assert clock.now > 120, "the user item outlasts the broker's old 120 s idle limit"
    assert session.ran == [1, 3], "the second admin item still runs through the broker"
    assert len(gateway.opened) == 1, "one UAC prompt for the run"
    assert summary.all_succeeded
    assert summary.brokered == {1, 3}


def test_a_broker_lost_before_an_item_restarts_with_only_the_unrun_admin_items(
    progress: ProgressLog,
) -> None:
    first = RecordingSession({1, 2, 4}, lost_before=2)
    second = RecordingSession({1, 2, 4})
    gateway = RecordingGateway(first, later=[second])
    runner = RecordingRunner()
    answers = Answers(BrokerRecovery.RESTART)
    plan = plan_of(
        item(1, decision=ADMIN), item(2, decision=ADMIN), item(3, decision=USER),
        item(4, decision=ADMIN),
    )  # fmt: skip

    summary = Executor(runner, gateway).run(plan, progress, CancelToken(), lost=answers)

    assert answers.asked == [("Broker error: idle timeout", 2)]
    assert [i.seq for i in gateway.opened[1]] == [2, 4], "only admin items that have not run"
    assert (first.ran, second.ran, runner.ran) == ([1], [2, 4], [3])
    assert summary.all_succeeded, "the item that had not started is not marked failed"
    assert (first.closed, second.closed) == (1, 1)
    assert summary.brokered == {1, 2, 4}


def test_a_broker_lost_mid_item_fails_it_and_never_reruns_it(progress: ProgressLog) -> None:
    first = RecordingSession({1, 2}, lost_during=1)
    second = RecordingSession({1, 2})
    gateway = RecordingGateway(first, later=[second])
    answers = Answers(BrokerRecovery.RESTART)
    plan = plan_of(item(1, decision=ADMIN), item(2, decision=ADMIN))

    summary = Executor(RecordingRunner(), gateway).run(plan, progress, CancelToken(), lost=answers)

    assert summary.results[1].status is ItemStatus.FAILED
    assert [i.seq for i in gateway.opened[1]] == [2], "item 1 may have run, so it is left out"
    assert second.ran == [2]
    assert answers.asked == [("The broker closed the pipe", 1)]


def test_one_by_one_runs_the_rest_through_the_runner(progress: ProgressLog) -> None:
    session = RecordingSession({1, 2, 3}, lost_before=2)
    gateway = RecordingGateway(session)
    runner = RecordingRunner()
    answers = Answers(BrokerRecovery.ONE_BY_ONE)
    plan = plan_of(item(1, decision=ADMIN), item(2, decision=ADMIN), item(3, decision=ADMIN))

    summary = Executor(runner, gateway).run(plan, progress, CancelToken(), lost=answers)

    assert runner.ran == [2, 3]
    assert len(answers.asked) == 1, "asked once for the rest of the run"
    assert len(gateway.opened) == 1, "no restart"
    assert summary.all_succeeded
    assert any("prompted one by one" in w for w in summary.warnings)


def test_stop_skips_the_item_and_the_rest(progress: ProgressLog) -> None:
    session = RecordingSession({1, 2}, lost_before=2)
    runner = RecordingRunner()
    plan = plan_of(item(1, decision=ADMIN), item(2, decision=ADMIN), item(3, decision=USER))

    summary = Executor(runner, RecordingGateway(session)).run(
        plan, progress, CancelToken(), lost=Answers(BrokerRecovery.STOP)
    )

    assert runner.ran == []
    assert [summary.results[s].status for s in (2, 3)] == [ItemStatus.SKIPPED] * 2
    assert "the broker stopped" in summary.results[2].message
    assert any("the run was stopped" in w for w in summary.warnings)


def test_without_anyone_to_ask_the_run_stops(progress: ProgressLog) -> None:
    session = RecordingSession({1}, lost_before=1)
    runner = RecordingRunner()

    summary = Executor(runner, RecordingGateway(session)).run(
        plan_of(item(1, decision=ADMIN)), progress, CancelToken()
    )

    assert runner.ran == [], "an admin item never runs unelevated without a choice"
    assert summary.results[1].status is ItemStatus.SKIPPED


def test_a_declined_restart_asks_again(progress: ProgressLog) -> None:
    session = RecordingSession({1}, lost_before=1)
    gateway = RecordingGateway(session, later=[None])
    answers = Answers(BrokerRecovery.RESTART, BrokerRecovery.ONE_BY_ONE)
    runner = RecordingRunner()

    summary = Executor(runner, gateway).run(
        plan_of(item(1, decision=ADMIN)), progress, CancelToken(), lost=answers
    )

    assert [reason for reason, _ in answers.asked] == [
        "Broker error: idle timeout",
        "The UAC prompt was declined",
    ]
    assert runner.ran == [1]
    assert summary.all_succeeded


class StartLog(NullJournal):
    """A journal that records which items started and finished."""

    def __init__(self) -> None:
        self.starts: list[int] = []
        self.finishes: list[int] = []

    @override
    def started(self, item: PlanItem, command: str) -> None:
        self.starts.append(item.seq)

    @override
    def finished(self, item: PlanItem, result: ItemResult) -> None:
        self.finishes.append(item.seq)


def test_cancelled_items_log_no_start(progress: ProgressLog) -> None:
    cancel = CancelToken()
    cancel.cancel()
    journal = StartLog()

    Executor(RecordingRunner()).run(plan_of(item(1), item(2)), progress, cancel, journal)

    assert journal.starts == [], "a cancelled item never started"
    assert journal.finishes == [1, 2]


# Windows Installer busy (ADR-0021)


class Gate:
    """An installer gate busy for the first ``polls`` checks."""

    def __init__(self, polls: int) -> None:
        self.polls = polls
        self.checks = 0

    def busy(self) -> str | None:
        self.checks += 1
        return "another setup" if self.checks <= self.polls else None


class BusyRunner(RecordingRunner):
    """A runner whose first ``times`` runs end with 1618."""

    def __init__(self, times: int) -> None:
        super().__init__()
        self._times = times

    @override
    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,
        installer_log: str | None = None,
        cancel: CancelToken | None = None,
    ) -> ItemResult:
        self.ran.append(item.seq)
        if self._times > 0:
            self._times -= 1
            return ItemResult(item.seq, ItemStatus.FAILED, exit_code=1618, message="busy")
        return ItemResult(item.seq, ItemStatus.SUCCEEDED)


def test_a_step_waits_while_windows_installer_is_busy(progress: ProgressLog) -> None:
    gate = Gate(polls=3)
    naps: list[float] = []
    runner = RecordingRunner()

    summary = Executor(runner, gate=gate, sleep=naps.append).run(
        plan_of(item(1)), progress, CancelToken()
    )

    assert runner.ran == [1]
    assert len(naps) == 3, "no real waiting: the sleep is injected"
    assert summary.all_succeeded
    notes = [e.output for e in progress.events if e.output]
    assert notes == [
        "Waiting for another installation to finish (another setup); s skips this step"
    ]


def test_skip_while_waiting_skips_only_that_step(progress: ProgressLog) -> None:
    cancel = CancelToken()
    runner = RecordingRunner()
    gate = Gate(polls=1)
    cancel.skip()

    summary = Executor(runner, gate=gate, sleep=lambda _s: None).run(
        plan_of(item(1), item(2)), progress, cancel
    )

    assert runner.ran == [2]
    assert summary.results[1].status is ItemStatus.SKIPPED
    assert "nothing ran" in summary.results[1].message


def test_cancel_while_waiting_stops_the_run(progress: ProgressLog) -> None:
    cancel = CancelToken()
    runner = RecordingRunner()

    def nap(_seconds: float) -> None:
        cancel.cancel()

    summary = Executor(runner, gate=Gate(polls=5), sleep=nap).run(
        plan_of(item(1), item(2)), progress, cancel
    )

    assert runner.ran == []
    assert summary.cancelled


def test_a_busy_installer_is_retried_after_waiting(progress: ProgressLog) -> None:
    runner = BusyRunner(times=1)

    summary = Executor(runner, gate=Gate(polls=0), sleep=lambda _s: None).run(
        plan_of(item(1)), progress, CancelToken()
    )

    assert runner.ran == [1, 1], "1618 means nothing ran, so one retry is safe"
    assert summary.all_succeeded


def test_busy_retries_are_bounded(progress: ProgressLog) -> None:
    runner = BusyRunner(times=10)

    summary = Executor(runner, gate=Gate(polls=0), sleep=lambda _s: None).run(
        plan_of(item(1)), progress, CancelToken()
    )

    assert runner.ran == [1, 1, 1]
    assert summary.results[1].exit_code == 1618


class BusySession(RecordingSession):
    """A broker session whose runs end with 1618 and an installer log elsewhere."""

    @override
    def run(
        self, seq: int, progress: ProgressSink, cancel: CancelToken | None = None
    ) -> ItemResult:
        self.ran.append(seq)
        return ItemResult(
            seq, ItemStatus.FAILED, exit_code=1618, message="busy", installer_log="temp.log"
        )


class KeepLog(NullJournal):
    """A journal that 'copies' installer logs by renaming them."""

    @override
    def keep_installer_log(self, seq: int, path: str) -> str:
        return f"run/{seq:03d}.installer.log"


def test_a_brokered_step_is_not_retried_and_its_log_is_kept(progress: ProgressLog) -> None:
    session = BusySession({1})

    summary = Executor(RecordingRunner(), RecordingGateway(session), gate=Gate(polls=0)).run(
        plan_of(item(1, decision=ADMIN)), progress, CancelToken(), KeepLog()
    )

    assert session.ran == [1], "the broker runs each item once"
    result = summary.results[1]
    assert result.message.endswith("run it again")
    assert result.installer_log == "run/001.installer.log"
