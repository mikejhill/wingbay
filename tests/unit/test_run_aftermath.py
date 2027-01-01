"""What a run says and offers after a failure, and what Review warns of beforehand."""

from __future__ import annotations

import io
import sys
from dataclasses import replace
from types import ModuleType
from typing import Self

import pytest

from tests.support.builders import ADMIN, ProgressLog, item, package
from wingbay.cli import Cli, Parser
from wingbay.demo import FakeCatalog, FakeRunner, FakeWorld, MemoryHistory
from wingbay.demo.world import FakeEntry
from wingbay.history import HistoryEntry
from wingbay.packages import Action, InstallerFacts, InstallerScope
from wingbay.planning import Plan, PlanItem, Request, Resolution, Route, RouteReason
from wingbay.planning.planner import DependencyLinks
from wingbay.runs import (
    CancelToken,
    ItemResult,
    ItemStatus,
    PackageService,
    ProgressSink,
    Retry,
    RunSummary,
    WindowsRestart,
)
from wingbay.runs.adapters.restart import KEYS
from wingbay.runs.core.confirmation import OLD_REMOVED, Confirmation
from wingbay.runs.core.denials import DENIED_BEFORE, UpgradeDenials
from wingbay.runs.core.executor import UPGRADE_DENIED, Executor
from wingbay.runs.core.path_notes import NOTE, PathNotes
from wingbay.runs.core.service import RESTART_PENDING
from wingbay.shared import ExitCodes

DENIED = 0x8A150114
RESTART_FIRST = 0x8A15010A
WIDGET = package()


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never wait on the real clock for a change these tests script as missing."""
    monkeypatch.setattr("wingbay.runs.core.confirmation.WAIT_SECONDS", 0.0)


class Runner:
    """Gives every item the same result."""

    def __init__(self, result: ItemResult) -> None:
        self.result = result

    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,  # noqa: ARG002 - protocol signature
        installer_log: str | None = None,  # noqa: ARG002 - protocol signature
        cancel: CancelToken | None = None,  # noqa: ARG002 - protocol signature
    ) -> ItemResult:
        return replace(self.result, seq=item.seq)


class State:
    def __init__(self, *, installed: bool | None) -> None:
        self.installed = installed
        self.asked: list[str] = []

    def is_installed(self, package_id: str) -> bool | None:
        self.asked.append(package_id)
        return self.installed

    def versions(self, package_id: str, scope: InstallerScope) -> tuple[str, ...] | None:  # noqa: ARG002 - protocol signature
        return None


class Restart:
    def __init__(self, *, pending: bool) -> None:
        self.answer = pending

    def pending(self) -> bool:
        return self.answer


def failed(code: int | None, *, seq: int = 1, old_removed: bool = False) -> ItemResult:
    return ItemResult(
        seq, ItemStatus.FAILED, exit_code=code, message="it failed", old_removed=old_removed
    )


def entry(
    *,
    code: int | None = DENIED,
    status: str = "failed",
    action: str = "upgrade",
    version: str | None = "2.0.0",
    package_id: str = WIDGET.id,
) -> HistoryEntry:
    return HistoryEntry(
        "2026-01-01T00:00:00+00:00", action, package_id, "Widget", "1.0.0", version,
        "user", status, exit_code=code,
    )  # fmt: skip


def service_of(
    *entries: HistoryEntry,
    result: ItemResult | None = None,
    installed: bool | None = True,
    restart: Restart | None = None,
) -> PackageService:
    world = FakeWorld()
    world.installed[WIDGET.id] = FakeEntry(WIDGET, InstallerFacts())
    history = MemoryHistory()
    history.append(list(entries))
    return PackageService(
        FakeCatalog(world),
        Runner(result) if result is not None else FakeRunner(world),
        history_store=history,
        installed_state=State(installed=installed),
        restart_state=restart,
    )


# A failed upgrade that removed the old version


def after(result: ItemResult, state: State, *, action: Action = Action.UPGRADE) -> ItemResult:
    plan = Plan((item(1, action=action),))
    executor = Executor(Runner(result), confirmation=Confirmation(state))
    return executor.run(plan, ProgressLog(), CancelToken()).results[1]


def test_a_failed_upgrade_that_left_nothing_installed_says_so_first() -> None:
    state = State(installed=False)

    result = after(failed(1603), state)

    assert result.old_removed is True
    assert result.message == f"{OLD_REMOVED}; it failed"
    assert (result.status, result.exit_code) == (ItemStatus.FAILED, 1603)
    assert state.asked == ["Contoso.Item1"]


@pytest.mark.parametrize("installed", [True, None])
def test_a_failed_upgrade_is_unmarked_when_the_package_is_there_or_unknown(
    *, installed: bool | None
) -> None:
    assert after(failed(1603), State(installed=installed)) == failed(1603)


@pytest.mark.parametrize(
    ("result", "action"),
    [
        (failed(None), Action.UPGRADE),
        (failed(1603), Action.INSTALL),
    ],
)
def test_only_a_finished_failed_upgrade_is_checked(result: ItemResult, action: Action) -> None:
    state = State(installed=False)

    assert after(result, state, action=action) == result
    assert state.asked == []


# Retry


def summary_of(*results: ItemResult) -> RunSummary:
    summary = RunSummary(Plan(tuple(item(r.seq) for r in results)))
    for result in results:
        summary.record(result)
    return summary


def test_retry_installs_a_package_whose_old_version_is_gone() -> None:
    retry = Retry.of(summary_of(failed(1603, old_removed=True)))

    (request,) = retry.requests
    assert request.action is Action.INSTALL
    assert request.package.id == "Contoso.Item1"
    assert request.package.installed_version is None
    assert request.package.available_version == "2.0.0"
    assert retry.left_out == ""


def test_retry_leaves_out_what_would_fail_the_same_way() -> None:
    retry = Retry.of(
        summary_of(
            failed(DENIED - 2**32, seq=1),
            failed(RESTART_FIRST, seq=2),
            failed(1603, seq=3),
            failed(None, seq=4),
            ItemResult(5, ItemStatus.SUCCEEDED),
        )
    )

    assert [(r.package.id, r.action) for r in retry.requests] == [
        ("Contoso.Item3", Action.UPGRADE),
        ("Contoso.Item4", Action.UPGRADE),
    ]
    assert retry.left_out == (
        "Not retried: Item1 (the publisher does not let WinGet upgrade it), "
        "Item2 (restart Windows first)."
    )


def test_the_cli_offers_the_install_command_when_the_old_version_is_gone() -> None:
    out = io.StringIO()
    service = service_of(result=failed(1603), installed=False)

    Cli(service, out=out, err=out, stdin=io.StringIO()).run(
        Parser.build().parse_args(["upgrade", WIDGET.id, "--yes"])
    )

    assert OLD_REMOVED in out.getvalue()
    assert f"Run It Yourself: winget install --exact --id {WIDGET.id}" in out.getvalue()


# Upgrades the publisher denies


def test_the_denied_version_is_skipped_and_explained() -> None:
    service = service_of(entry(code=DENIED - 2**32, package_id=WIDGET.id.upper()))

    proposal = service.propose([Request(WIDGET, Action.UPGRADE)])
    summary = service.run_queue(proposal, ProgressLog(), CancelToken())

    (step,) = proposal.plan.items
    assert step.decision.blocked is True
    assert step.decision.can_promote is False
    assert (step.route, step.decision.reason) == (Route.USER, RouteReason.UPGRADE_DENIED)
    assert proposal.blocked_note is None
    assert proposal.notes == (proposal.denied_note,)
    assert proposal.denied_note is not None
    assert proposal.denied_note.startswith("1 upgrade(s) will be skipped")
    assert WIDGET.id in proposal.denied_note
    assert (summary.results[1].status, summary.results[1].message) == (
        ItemStatus.SKIPPED,
        UPGRADE_DENIED,
    )


def test_choosing_a_route_does_not_run_a_denied_upgrade() -> None:
    service = service_of(entry())
    proposal = service.propose([Request(WIDGET, Action.UPGRADE)])

    revised = service.revise(proposal, {WIDGET.id: Route.ADMIN})

    assert revised.plan.items[0].decision.blocked is True


def test_a_skip_does_not_make_wingbay_forget_a_denial() -> None:
    denials = UpgradeDenials.of([entry(), entry(code=None, status="skipped")])

    assert denials.versions == {"contoso.widget": "2.0.0"}


@pytest.mark.parametrize(
    "entries",
    [
        [],
        [entry(code=1603)],
        [entry(code=None)],
        [entry(action="install")],
        [entry(), entry(code=0, status="succeeded", version="3.0.0")],
    ],
)
def test_nothing_is_remembered_without_a_standing_denial(entries: list[HistoryEntry]) -> None:
    plan = Plan((item(1, pkg=WIDGET),))

    assert UpgradeDenials.of(entries).applied(plan) == plan


def test_a_newer_version_runs_with_a_note() -> None:
    denials = UpgradeDenials.of([entry(version="1.5.0")])
    plain = item(1, pkg=WIDGET)

    (step,) = denials.applied(Plan((plain,))).items
    (noted,) = denials.applied(Plan((replace(plain, note="first"),))).items

    assert step == replace(plain, note=DENIED_BEFORE)
    assert noted.note == f"first; {DENIED_BEFORE}"


def test_other_actions_on_a_denied_package_are_untouched() -> None:
    plan = Plan((item(1, pkg=WIDGET, action=Action.UNINSTALL),))

    assert UpgradeDenials.of([entry()]).applied(plan) == plan


# A pending restart


@pytest.mark.parametrize("pending", [True, False])
def test_review_warns_of_a_pending_restart(*, pending: bool) -> None:
    service = service_of(restart=Restart(pending=pending))

    proposal = service.propose([Request(WIDGET, Action.UPGRADE)])

    assert (RESTART_PENDING in proposal.warnings) is pending


class FakeRegistry(ModuleType):
    """The part of ``winreg`` the adapter uses, with a set of keys that exist."""

    HKEY_LOCAL_MACHINE = 1
    KEY_READ = 2
    KEY_WOW64_64KEY = 4

    def __init__(self, *keys: str, error: type[OSError] = FileNotFoundError) -> None:
        super().__init__("winreg")
        self.keys = keys
        self.error = error

    def OpenKey(self, _root: int, key: str, _reserved: int, _access: int) -> FakeRegistry:  # noqa: N802 - winreg's name
        if key not in self.keys:
            raise self.error
        return self

    def __enter__(self) -> Self:
        """Open the key."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Close the key."""


@pytest.mark.parametrize(
    ("registry", "expected"),
    [
        (FakeRegistry(KEYS[0]), True),
        (FakeRegistry(KEYS[1]), True),
        (FakeRegistry(), False),
        (FakeRegistry(error=PermissionError), False),
    ],
)
def test_a_restart_is_pending_when_windows_keeps_either_key(
    monkeypatch: pytest.MonkeyPatch, registry: FakeRegistry, *, expected: bool
) -> None:
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setattr(sys, "platform", "win32")

    assert WindowsRestart().pending() is expected


# Windows features on admin steps


@pytest.mark.parametrize("known", [True, False])
def test_an_admin_step_says_which_windows_features_it_needs(*, known: bool) -> None:
    others = {"contoso.widget": ("Windows Features",)} if known else {}
    links = DependencyLinks(Resolution(others=others))

    (step,) = links.apply((item(1, pkg=WIDGET, decision=ADMIN),))

    assert step.note == ("needs Windows features" if known else None)
    assert step.decision == ADMIN


# PATH notes


def output(*folders: str) -> ItemResult:
    lines = [f"Review PATH for '{f}'. Existing entries were preserved." for f in folders]
    return ItemResult(1, ItemStatus.SUCCEEDED, output="\n".join(["Successfully installed", *lines]))


def test_path_entries_winget_left_are_listed_once() -> None:
    note = PathNotes.of(summary_of(output("C:\\fake\\a", "C:\\fake\\b", "C:\\fake\\a")))

    assert note == f"{NOTE}\n  C:\\fake\\a\n  C:\\fake\\b"


def test_a_long_list_of_path_entries_is_cut() -> None:
    note = PathNotes.of(summary_of(output(*(f"C:\\fake\\{n}" for n in range(7)))))

    assert note is not None
    assert note.splitlines()[1:] == [
        *(f"  C:\\fake\\{n}" for n in range(5)),
        "  and 2 more; see the run log",
    ]


def test_no_path_note_without_entries() -> None:
    assert PathNotes.of(summary_of(output())) is None


def test_the_summary_warns_of_path_entries() -> None:
    service = service_of(result=output("C:\\fake\\a"))
    proposal = service.propose([Request(WIDGET, Action.UPGRADE)])

    summary = service.run_queue(proposal, ProgressLog(), CancelToken())

    assert summary.warnings == [f"{NOTE}\n  C:\\fake\\a"]


# Exit codes


def test_an_installer_that_did_not_start_is_explained_as_a_guess() -> None:
    assert ExitCodes.describe(0x800704C7) == "0x800704C7 (Windows did not start the installer)"
    assert "may have been" in (ExitCodes.explain(0x800704C7) or "")


def test_a_needed_restart_does_not_blame_the_installer() -> None:
    meaning = ExitCodes.explain(RESTART_FIRST) or ""

    assert "Restart, then run it again" in meaning
    assert "installer failed" not in meaning


def test_retrying_the_uninstall_of_one_version_keeps_the_version() -> None:
    step = item(1, action=Action.UNINSTALL, target="1.0")
    summary = RunSummary(Plan((step,)))
    summary.record(failed(1603))

    assert [r.version for r in Retry.of(summary).requests] == ["1.0"]
