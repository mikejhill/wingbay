"""Reading ahead for Review: what is reused, and when it is read again (ADR-0044)."""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import override

import pytest

from tests.support.builders import package
from wingbay.demo import FakeCatalog, FakeInstalled, FakeRunner, FakeSettingsProbe, FakeWorld
from wingbay.demo.world import FakeManifests
from wingbay.packages import (
    Action,
    CatalogEntry,
    CatalogError,
    InstallerFacts,
    Package,
    WingetRead,
)
from wingbay.packages.adapters.winget_read import ATTEMPTS, INTERNAL_ERROR
from wingbay.planning import Request
from wingbay.risks import RiskySetting, SettingsUnreadableError
from wingbay.runs import CancelToken, PackageService
from wingbay.runs.core.errors import ReadsStoppedError
from wingbay.runs.core.reads import READ_SECONDS, KnownFacts, RecentReads
from wingbay.shared import AppError


class Clock:
    """A clock that moves only when told to."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class Counted:
    """A read that counts its calls and answers with the count."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> int:
        self.calls += 1
        return self.calls


# RecentReads


def test_a_recent_read_is_reused_until_it_is_too_old() -> None:
    clock, read = Clock(), Counted()
    reads = RecentReads(clock=clock)
    assert reads.get("key", read) == 1

    clock.now += READ_SECONDS - 1
    assert reads.get("key", read) == 1

    clock.now += 1
    assert reads.get("key", read) == 2


def test_a_second_thread_waits_for_the_read_on_its_way() -> None:
    reads = RecentReads()
    started, release = threading.Event(), threading.Event()
    extra = Counted()

    def slow() -> str:
        started.set()
        assert release.wait(5)
        return "slow"

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(reads.get, "key", slow)
        assert started.wait(5)
        second = pool.submit(reads.get, "key", extra)
        release.set()

        assert (first.result(5), second.result(5)) == ("slow", "slow")
    assert extra.calls == 0


def test_a_read_cleared_on_its_way_is_not_kept() -> None:
    reads = RecentReads()

    def cleared_meanwhile() -> str:
        reads.clear()
        return "old"

    assert reads.get("key", cleared_meanwhile) == "old"

    assert reads.get("key", lambda: "new") == "new"


def test_a_failed_read_is_tried_again() -> None:
    reads = RecentReads()

    def fail() -> str:
        msg = "no answer"
        raise AppError(msg)

    with pytest.raises(AppError, match="no answer"):
        reads.get("key", fail)

    assert reads.get("key", lambda: "answer") == "answer"


def test_a_refused_result_is_returned_but_not_kept() -> None:
    reads = RecentReads()
    unreadable: Callable[[], str | None] = lambda: None  # noqa: E731 - typed for get()

    assert reads.get("key", unreadable, keep=lambda v: v is not None) is None

    assert reads.get("key", lambda: "answer") == "answer"


def test_no_read_starts_after_a_stop() -> None:
    reads, read = RecentReads(), Counted()
    reads.stop()

    with pytest.raises(ReadsStoppedError):
        reads.get("key", read)

    assert read.calls == 0


# PackageService


class CountingCatalog(FakeCatalog):
    """A fake catalog that records which facts it was asked for."""

    def __init__(self, world: FakeWorld) -> None:
        super().__init__(world)
        self.asked: list[tuple[Action, str]] = []

    @override
    def facts(self, action: Action, packages: Sequence[Package]) -> dict[str, InstallerFacts]:
        self.asked += [(action, p.id) for p in packages]
        return super().facts(action, packages)


class CountingManifests(FakeManifests):
    """Fake manifests that record every read."""

    def __init__(self, entries: Sequence[CatalogEntry] = ()) -> None:
        super().__init__(entries)
        self.asked: list[str] = []

    @override
    def read(
        self, package_id: str, version: str | None = None, source: str | None = None
    ) -> CatalogEntry | None:
        self.asked.append(package_id)
        return super().read(package_id, version, source)


class CountingProbe(FakeSettingsProbe):
    """A fake settings probe that counts its reads."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    @override
    def risky(self) -> tuple[RiskySetting, ...]:
        self.calls += 1
        return super().risky()


class Rig:
    """A service whose slow reads are counted."""

    def __init__(self) -> None:
        self.world = FakeWorld.generate(40)
        self.catalog = CountingCatalog(self.world)
        self.probe = CountingProbe()
        self.service = PackageService(
            self.catalog,
            FakeRunner(self.world),
            settings_probe=self.probe,
            installed_state=FakeInstalled(self.world),
        )
        self.upgrades = [
            Request(p, Action.UPGRADE) for p in self.service.installed() if p.is_upgradable
        ]
        self.manifests = CountingManifests(
            [CatalogEntry(r.package.id, r.package.name, "2.0", "winget") for r in self.upgrades]
        )
        self.service.dependency_reader = self.manifests

    @property
    def counts(self) -> tuple[int, int, int]:
        """How many facts, manifests, and settings were read."""
        return len(self.catalog.asked), len(self.manifests.asked), self.probe.calls


def test_a_prepared_plan_needs_no_slow_read() -> None:
    rig = Rig()
    requests = rig.upgrades[:3]
    rig.service.prepare(requests)
    before = rig.counts

    proposal = rig.service.propose(requests)

    assert rig.counts == before == (3, 3, 1)
    assert [i.package for i in proposal.plan.items] == [r.package for r in requests]


def test_the_plan_follows_the_request_not_what_was_prepared() -> None:
    rig = Rig()
    rig.service.prepare(rig.upgrades[:3])

    proposal = rig.service.propose(rig.upgrades[2:4])

    assert [i.package for i in proposal.plan.items] == [r.package for r in rig.upgrades[2:4]]
    assert rig.counts == (4, 4, 1)


def test_the_admin_column_saves_the_plan_its_facts() -> None:
    rig = Rig()
    request = rig.upgrades[0]
    rig.service.privileges(Action.UPGRADE, [request.package])

    rig.service.propose([request])

    assert rig.catalog.asked == [(Action.UPGRADE, request.package.id)]


@pytest.mark.parametrize("change", ["refresh", "run"])
def test_a_refresh_or_a_run_makes_the_next_plan_read_again(change: str) -> None:
    rig = Rig()
    request = rig.upgrades[0]
    proposal = rig.service.propose([request])
    if change == "refresh":
        rig.service.installed()
    else:
        rig.service.run_queue(proposal, lambda _progress: None, CancelToken())

    rig.service.propose([request])

    assert rig.counts == (2, 2, 2)


def test_an_unreadable_manifest_is_read_again() -> None:
    rig = Rig()
    rig.service.dependency_reader = unreadable = CountingManifests()
    requests = rig.upgrades[:1]
    rig.service.prepare(requests)

    rig.service.propose(requests)

    assert unreadable.asked == [requests[0].package.id] * 2


def test_unreadable_settings_are_read_again() -> None:
    rig = Rig()
    policy = RiskySetting("EnableHashOverride", "--flag", "skip a check", "Change it.")
    setting = RiskySetting("LocalManifestFiles", "--flag", "skip a check", "Change it.")
    answers: list[Callable[[], tuple[RiskySetting, ...]]] = [lambda: (policy, setting)]

    def fail() -> tuple[RiskySetting, ...]:
        raise SettingsUnreadableError((policy,))

    answers.append(fail)

    class Flaky(FakeSettingsProbe):
        @override
        def risky(self) -> tuple[RiskySetting, ...]:
            return answers.pop()()

    rig.service.settings_probe = Flaky()

    assert rig.service.propose(rig.upgrades[:1]).risks == (policy,), "what the policies say"
    assert rig.service.propose(rig.upgrades[:1]).risks == (policy, setting)


# WingetRead


@pytest.mark.parametrize(
    ("codes", "runs"),
    [
        ([0], 1),
        ([INTERNAL_ERROR, INTERNAL_ERROR - (1 << 32), 0], 3),
        ([INTERNAL_ERROR] * (ATTEMPTS + 1), ATTEMPTS),
        ([0x8A150014, 0], 1),
    ],
)
def test_a_read_runs_again_only_after_an_internal_error(
    monkeypatch: pytest.MonkeyPatch, codes: list[int], runs: int
) -> None:
    left = iter(codes)
    commands: list[list[str]] = []

    def run(command: list[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
        commands.append(command)
        return subprocess.CompletedProcess(command, next(left))

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)

    done = WingetRead.run(["winget.exe", "show"], 1)

    assert commands == [["winget.exe", "show"]] * runs
    assert done.returncode == codes[runs - 1]


def test_preparing_what_cannot_run_raises_nothing() -> None:
    rig = Rig()
    missing = Request(package("Contoso.Missing", installed=None), Action.UNINSTALL)

    rig.service.prepare([missing])


def test_a_stopped_service_reads_no_manifest() -> None:
    rig = Rig()
    rig.service.stop_reads()

    rig.service.prepare(rig.upgrades[:3])

    assert rig.manifests.asked == []


def test_failed_facts_are_read_again() -> None:
    rig = Rig()
    facts, wanted = KnownFacts(), [rig.upgrades[0].package]
    rig.catalog.fail_next = "facts"
    with pytest.raises(CatalogError):
        facts.read(rig.catalog, Action.UPGRADE, wanted)

    assert facts.read(rig.catalog, Action.UPGRADE, wanted).keys() == {wanted[0].id}


def test_facts_of_an_old_list_never_join_the_new_one() -> None:
    rig = Rig()
    facts, wanted = KnownFacts(), [rig.upgrades[0].package]

    class ListedMeanwhile(CountingCatalog):
        @override
        def facts(self, action: Action, packages: Sequence[Package]) -> dict[str, InstallerFacts]:
            facts.clear()
            return super().facts(action, packages)

    facts.read(ListedMeanwhile(rig.world), Action.UPGRADE, wanted)
    facts.read(rig.catalog, Action.UPGRADE, wanted)

    assert rig.catalog.asked == [(Action.UPGRADE, wanted[0].id)]
