"""The action queue: per-package rules, contradictions, run order, and queued runs."""

from __future__ import annotations

from typing import override

import pytest

from tests.support.builders import package
from wingbay.demo import FakeCatalog, FakePins, FakeRunner, FakeWorld
from wingbay.demo.world import FakeEntry
from wingbay.packages import Action, InstallerFacts, Package
from wingbay.pins import Pin, PinError, PinKind, PinOutcome
from wingbay.planning import (
    RUN_ORDER,
    ActionQueue,
    PinRequest,
    PlanError,
    QueueCheck,
    Request,
    Step,
)
from wingbay.planning.planner import ACTION_ORDER
from wingbay.planning.queue import QueueEntry, QueueRules
from wingbay.runs import CancelToken, ItemStatus, PackageService, PinStepResult, Progress
from wingbay.runs.core.service import INSTALL_FAILED, UNPIN_FAILED

OLD = package("Contoso.Old")
CURRENT = package("Contoso.Current", available=None)
NEW = package("Fabrikam.New", installed=None)
PINNED = package("Contoso.Held", pinned=True)
BLOCKING = Pin(PINNED.id, PinKind.BLOCKING, "winget")


def test_the_run_order_is_unpin_uninstall_install_upgrade_pin() -> None:
    assert RUN_ORDER == (Step.UNPIN, Step.UNINSTALL, Step.INSTALL, Step.UPGRADE, Step.PIN)
    assert ACTION_ORDER == (Action.UNINSTALL, Action.INSTALL, Action.UPGRADE)
    assert [step.action for step in RUN_ORDER] == [
        None,
        Action.UNINSTALL,
        Action.INSTALL,
        Action.UPGRADE,
        None,
    ]


def test_entry_steps_come_in_run_order() -> None:
    entry = QueueEntry(
        PINNED, Action.UPGRADE, unpin=BLOCKING, pin=PinRequest(PINNED, PinKind.PINNING)
    )

    assert entry.steps == (Step.UNPIN, Step.UPGRADE, Step.PIN)


@pytest.mark.parametrize(
    ("first", "then", "subject", "left"),
    [
        (Step.UPGRADE, Step.UPGRADE, OLD, (Step.UPGRADE,)),
        (Step.UPGRADE, Step.UNINSTALL, OLD, (Step.UNINSTALL,)),
        (Step.UNINSTALL, Step.UPGRADE, OLD, (Step.UPGRADE,)),
        (Step.PIN, Step.UNINSTALL, OLD, (Step.UNINSTALL,)),
        (Step.UNINSTALL, Step.PIN, OLD, (Step.PIN,)),
        (Step.UNPIN, Step.PIN, PINNED, (Step.PIN,)),
        (Step.PIN, Step.UNPIN, PINNED, (Step.UNPIN,)),
        (Step.UPGRADE, Step.PIN, OLD, (Step.UPGRADE, Step.PIN)),
        (Step.UNPIN, Step.UNINSTALL, PINNED, (Step.UNPIN, Step.UNINSTALL)),
    ],
)
def test_the_newest_step_replaces_what_it_contradicts(
    first: Step, then: Step, subject: Package, left: tuple[Step, ...]
) -> None:
    queue = ActionQueue()
    request = PinRequest(subject, PinKind.PINNING)
    pin = BLOCKING if subject.pinned else None

    results = [queue.add(step, subject, pin, request) for step in (first, then)]

    assert results == [None, None]
    assert queue.steps(subject.id) == left


@pytest.mark.parametrize(
    ("step", "subject", "reason"),
    [
        (Step.UPGRADE, NEW, "not installed"),
        (Step.UPGRADE, CURRENT, "up to date"),
        (Step.INSTALL, OLD, "already installed"),
        (Step.UNINSTALL, NEW, "not installed"),
        (Step.UNPIN, OLD, "not pinned"),
        (Step.PIN, NEW, "not installed"),
    ],
)
def test_steps_that_do_not_fit_the_row_are_refused(
    step: Step, subject: Package, reason: str
) -> None:
    assert QueueRules.reason(step, subject, None) == reason


def test_a_refused_step_is_not_queued() -> None:
    queue = ActionQueue()

    reason = queue.add(Step.UPGRADE, CURRENT, None)

    assert reason is not None
    assert "up to date" in reason
    assert queue.steps(CURRENT.id) == ()


def test_queueing_again_uses_the_refreshed_package() -> None:
    queue = ActionQueue()
    queue.add(Step.UPGRADE, OLD, None)
    refreshed = package(OLD.id, available="3.0.0")

    queue.add(Step.UPGRADE, refreshed, None)

    assert [entry.package for entry in queue.entries()] == [refreshed]


def test_a_pin_may_follow_a_queued_install() -> None:
    queue = ActionQueue()
    queue.add(Step.INSTALL, NEW, None)

    result = queue.add(Step.PIN, NEW, None, PinRequest(NEW, PinKind.BLOCKING))
    assert result is None
    assert queue.steps(NEW.id) == (Step.INSTALL, Step.PIN)
    assert len(queue) == 2


@pytest.mark.parametrize("kind", [PinKind.BLOCKING, PinKind.PINNING])
def test_replacing_an_unpin_drops_the_upgrade_that_relied_on_it(kind: PinKind) -> None:
    pin = Pin(PINNED.id, kind, "winget")
    queue = ActionQueue()
    queue.add(Step.UNPIN, PINNED, pin)
    queue.add(Step.UPGRADE, PINNED, pin)

    result = queue.add(Step.PIN, PINNED, pin, PinRequest(PINNED, PinKind.GATING, "1.*"))

    assert result is None
    assert queue.steps(PINNED.id) == (Step.PIN,)


def test_pinning_keeps_an_upgrade_that_never_relied_on_an_unpin() -> None:
    queue = ActionQueue()
    pin = Pin(PINNED.id, PinKind.PINNING, "winget")
    queue.add(Step.UPGRADE, PINNED, pin)

    queue.add(Step.PIN, PINNED, pin, PinRequest(PINNED, PinKind.BLOCKING))

    assert queue.steps(PINNED.id) == (Step.UPGRADE, Step.PIN)


@pytest.mark.parametrize(
    ("step", "subject", "unpin", "asks"),
    [
        (Step.UPGRADE, PINNED, None, True),
        (Step.UNINSTALL, PINNED, None, True),
        (Step.UPGRADE, PINNED, BLOCKING, False),
        (Step.UPGRADE, OLD, None, False),
        (Step.UNPIN, PINNED, None, False),
        (Step.PIN, PINNED, None, False),
    ],
)
def test_only_a_package_action_without_an_unpin_overrides_a_pin(
    step: Step, subject: Package, unpin: Pin | None, asks: bool
) -> None:
    assert QueueRules.overrides_pin(step, subject, QueueEntry(subject, unpin=unpin)) is asks


def test_a_pinned_package_with_nothing_queued_overrides_its_pin() -> None:
    assert QueueRules.overrides_pin(Step.UPGRADE, PINNED)


def test_remove_dequeues_every_step_of_a_package() -> None:
    queue = ActionQueue()
    queue.add(Step.UNPIN, PINNED, BLOCKING)
    queue.add(Step.UPGRADE, PINNED, BLOCKING)

    removed = [queue.remove(PINNED.id) for _ in range(2)]

    assert removed == [(Step.UNPIN, Step.UPGRADE), ()]
    assert PINNED.id not in queue


@pytest.mark.parametrize("step", [Step.UPGRADE, Step.UNINSTALL])
@pytest.mark.parametrize("kind", [PinKind.BLOCKING, PinKind.PINNING])
def test_removing_an_unpin_takes_the_action_that_relied_on_it(kind: PinKind, step: Step) -> None:
    pin = Pin(PINNED.id, kind, "winget")
    queue = ActionQueue()
    queue.add(Step.UNPIN, PINNED, pin)
    queue.add(step, PINNED, pin)

    removed = [queue.remove(PINNED.id, Step.UNPIN, pin) for _ in range(2)]

    assert removed == [(Step.UNPIN, step), ()]


def test_removing_an_install_takes_the_pin_that_follows_it() -> None:
    queue = ActionQueue()
    queue.add(Step.INSTALL, NEW, None)
    queue.add(Step.PIN, NEW, None, PinRequest(NEW, PinKind.PINNING))

    removed = queue.remove(NEW.id, Step.INSTALL)

    assert removed == (Step.INSTALL, Step.PIN)
    assert NEW.id not in queue


def test_a_pin_step_needs_a_request() -> None:
    with pytest.raises(ValueError, match="pin request"):
        ActionQueue().add(Step.PIN, OLD, None)


def test_revalidate_refreshes_packages_and_drops_what_no_longer_fits() -> None:
    queue = ActionQueue()
    queue.add(Step.UPGRADE, OLD, None)
    queue.add(Step.PIN, OLD, None, PinRequest(OLD, PinKind.PINNING))
    queue.add(Step.INSTALL, NEW, None)
    fresh = {OLD.id: package("Contoso.Old", available=None)}

    dropped = queue.revalidate(fresh.get, lambda _p: None)

    assert [(p.id, s) for p, s in dropped] == [
        (OLD.id, Step.UPGRADE),
        (NEW.id, Step.INSTALL),
    ]
    assert queue.steps(OLD.id) == (Step.PIN,)
    assert queue.pins()[0].package is fresh[OLD.id]


def test_queue_lists_requests_unpins_and_pins() -> None:
    queue = ActionQueue()
    queue.add(Step.UNPIN, PINNED, BLOCKING)
    queue.add(Step.UPGRADE, PINNED, BLOCKING)
    queue.add(Step.UNINSTALL, CURRENT, None)

    assert queue.requests() == [
        Request(PINNED, Action.UPGRADE),
        Request(CURRENT, Action.UNINSTALL),
    ]
    assert queue.unpins() == [BLOCKING]
    assert queue.pins() == []
    assert [e.package for e in queue.entries()] == [PINNED, CURRENT]
    assert queue.entry(OLD.id) is None
    queue.clear()
    assert len(queue) == 0


@pytest.mark.parametrize(
    ("requests", "unpins", "pins", "message"),
    [
        ([], [BLOCKING, BLOCKING], [], "more than one pin change"),
        ([], [BLOCKING], [PinRequest(PINNED, PinKind.PINNING)], "more than one pin change"),
        (
            [Request(OLD, Action.UNINSTALL)],
            [],
            [PinRequest(OLD, PinKind.PINNING)],
            "pinned and uninstalled",
        ),
        ([], [], [PinRequest(OLD, PinKind.GATING, "1..*x")], "not a version range"),
    ],
)
def test_queue_check_rejects_what_the_run_order_cannot_resolve(
    requests: list[Request], unpins: list[Pin], pins: list[PinRequest], message: str
) -> None:
    with pytest.raises(PlanError, match=message):
        QueueCheck.check(requests, unpins, pins)


# Queued runs


class Rig:
    """A fake world with a service over it, recording every step in order."""

    def __init__(self) -> None:
        self.world = FakeWorld()
        for pkg in (OLD, CURRENT, PINNED):
            self.world.installed[pkg.id] = FakeEntry(pkg, InstallerFacts(source="winget"))
        for pkg in (OLD, NEW, PINNED):
            self.world.catalog[pkg.id] = FakeEntry(pkg, InstallerFacts(source="winget"))
        self.pins = RecordingPins(self.world)
        self.pins.add(PINNED, PinKind.BLOCKING, None)
        self.pins.log.clear()
        self.runner = FakeRunner(self.world)
        self.service = PackageService(FakeCatalog(self.world), self.runner, pin_store=self.pins)
        self.events: list[str] = []

    def progress(self, event: Progress) -> None:
        if event.status.is_final:
            self.events.append(f"item {event.seq} {event.status}")

    def pin_progress(self, result: PinStepResult) -> None:
        self.events.append(f"{result.step} {result.package.id} {result.status}")


class RecordingPins(FakePins):
    """FakePins that can fail chosen ids and logs each change."""

    def __init__(self, world: FakeWorld) -> None:
        super().__init__(world)
        self.failing: set[str] = set()
        self.log: list[str] = []

    @override
    def add(self, package: Package, kind: PinKind, version: str | None) -> PinOutcome:
        self.log.append(f"pin {package.id}")
        return super().add(package, kind, version)

    @override
    def remove(self, pin: Pin) -> PinOutcome:
        self.log.append(f"unpin {pin.package_id}")
        if pin.package_id in self.failing:
            msg = "Simulated unpin failure"
            raise PinError(msg)
        return super().remove(pin)


def test_a_queued_run_unpins_first_and_pins_last() -> None:
    rig = Rig()
    proposal = rig.service.propose(
        [
            Request(OLD, Action.UPGRADE),
            Request(NEW, Action.INSTALL),
            Request(PINNED, Action.UPGRADE),
        ],
        unpins=[BLOCKING],
        pins=[PinRequest(OLD, PinKind.PINNING)],
    )

    summary = rig.service.run_queue(proposal, rig.progress, CancelToken(), rig.pin_progress)

    assert proposal.steps == 5
    assert [i.package.id for i in proposal.plan.items] == [NEW.id, OLD.id, PINNED.id]
    assert rig.events == [
        f"unpin {PINNED.id} running",
        f"unpin {PINNED.id} done",
        "item 1 done",
        "item 2 done",
        "item 3 done",
        f"pin {OLD.id} running",
        f"pin {OLD.id} done",
    ]
    assert summary.all_succeeded
    assert summary.count(ItemStatus.SUCCEEDED) == 5
    assert [r.command.split()[:3] for r in summary.pin_results] == [
        ["winget", "pin", "remove"],
        ["winget", "pin", "add"],
    ]


def test_a_failed_unpin_skips_that_packages_upgrade() -> None:
    rig = Rig()
    rig.pins.failing.add(PINNED.id)
    proposal = rig.service.propose(
        [Request(PINNED, Action.UPGRADE), Request(OLD, Action.UPGRADE)], unpins=[BLOCKING]
    )

    summary = rig.service.run_queue(proposal, rig.progress, CancelToken())

    held = next(i for i in proposal.plan.items if i.package.id == PINNED.id)
    assert summary.results[held.seq].status is ItemStatus.SKIPPED
    assert summary.results[held.seq].message == UNPIN_FAILED
    assert summary.pin_results[0].status is ItemStatus.FAILED
    assert "Simulated unpin failure" in summary.pin_results[0].message
    assert [i.package.id for i in summary.plan.items] == [PINNED.id, OLD.id], "the full plan"
    assert len(rig.runner.ran) == 1
    assert not summary.all_succeeded


def test_a_pin_after_a_failed_install_is_skipped() -> None:
    rig = Rig()
    broken = package("Contoso.InstallBroken", installed=None)
    rig.world.catalog[broken.id] = FakeEntry(broken, InstallerFacts(source="winget"))
    proposal = rig.service.propose(
        [Request(broken, Action.INSTALL)], pins=[PinRequest(broken, PinKind.PINNING)]
    )

    summary = rig.service.run_queue(proposal, rig.progress, CancelToken())

    assert summary.pin_results[0].status is ItemStatus.SKIPPED
    assert summary.pin_results[0].message == INSTALL_FAILED
    assert rig.pins.log == []


def test_pin_changes_alone_run_without_a_plan() -> None:
    rig = Rig()
    proposal = rig.service.propose([], pins=[PinRequest(CURRENT, PinKind.GATING, "1.*")])

    summary = rig.service.run_queue(proposal, rig.progress, CancelToken())

    assert proposal.plan.is_empty
    assert not proposal.is_empty
    assert summary.all_succeeded
    assert summary.pin_results[0].detail == "Gating 1.*"
    assert rig.pins.pins()[-1].version == "1.*"


def test_a_cancelled_run_skips_pin_changes_not_started() -> None:
    rig = Rig()
    cancel = CancelToken()
    cancel.cancel()
    proposal = rig.service.propose(
        [Request(OLD, Action.UPGRADE)],
        unpins=[BLOCKING],
        pins=[PinRequest(CURRENT, PinKind.PINNING)],
    )

    summary = rig.service.run_queue(proposal, rig.progress, cancel)

    assert summary.cancelled
    assert [r.status for r in summary.pin_results] == [ItemStatus.SKIPPED, ItemStatus.SKIPPED]
    assert rig.pins.log == []


def test_pin_changes_need_a_pin_store() -> None:
    world = FakeWorld()
    service = PackageService(FakeCatalog(world), FakeRunner(world))

    with pytest.raises(PlanError, match="Pins are not available"):
        service.propose([], unpins=[BLOCKING])


def test_revise_keeps_the_pin_changes() -> None:
    rig = Rig()
    proposal = rig.service.propose([Request(OLD, Action.UPGRADE)], unpins=[BLOCKING])

    revised = rig.service.revise(proposal, {})

    assert revised.unpins == (BLOCKING,)
    assert revised.steps == 2
