"""Dependencies as their own plan steps (ADR-0022). Every package here is fictitious."""

from __future__ import annotations

import subprocess
from dataclasses import replace

import pytest

from tests.support.builders import ProgressLog, item, package
from wingbay.backend.fake import FakeManifests
from wingbay.core.commands import WingetCommand
from wingbay.core.dependencies import DependencyResolver
from wingbay.core.executor import Executor
from wingbay.core.planner import Planner, Request, Resolution
from wingbay.core.ports import CancelToken, ProgressSink
from wingbay.core.router import ElevationRouter
from wingbay.elevation.protocol import ENTRY_KEYS, PlanRules
from wingbay.models import ItemResult, ItemStatus, Plan, PlanItem, Route
from wingbay.packages import (
    Action,
    CatalogEntry,
    Dependency,
    ElevationRequirement,
    InstallerFacts,
    InstallerScope,
    Package,
    WingetShow,
    WinGetVersion,
)
from wingbay.packages.adapters.manifest import ShowParser

SHOW = """\
Found Contoso Viewer [Contoso.Viewer]
Version: 2.0.0
Publisher: Contoso
Installer:
  Installer Type: nullsoft
  Dependencies:
    - Windows Features:
        Contoso-Feature
    - Package Dependencies:
        Fabrikam.Runtime [>= 1.5]
        Fabrikam.Codecs
  Offline Distribution Supported: true
"""

PLAIN = """\
Found Contoso Notes [Contoso.Notes]
Version: 3.1
Installer:
  Installer Type: msi
"""

VIEWER = CatalogEntry(
    "Contoso.Viewer", "Viewer", "2.0.0", "winget", (Dependency("Fabrikam.Runtime", "1.5"),)
)
RUNTIME = CatalogEntry("Fabrikam.Runtime", "Fabrikam Runtime", "1.6.0", "winget")
CODECS = CatalogEntry(
    "Fabrikam.Codecs", "Fabrikam Codecs", "4.0", "winget", (Dependency("Fabrikam.Runtime"),)
)
USER_FACTS = InstallerFacts(ElevationRequirement.UNKNOWN, InstallerScope.USER)
ADMIN_FACTS = InstallerFacts(ElevationRequirement.ELEVATION_REQUIRED, InstallerScope.SYSTEM)


def upgrade(package_id: str = "Contoso.Viewer") -> Request:
    return Request(package(package_id, name="Viewer"), Action.UPGRADE)


def resolve(
    requests: list[Request], entries: list[CatalogEntry], installed: tuple[Package, ...] = ()
) -> Resolution:
    known = {p.id.casefold(): p for p in installed}
    return DependencyResolver(FakeManifests(entries), known).resolve(requests)


# Reading winget show


def test_show_gives_package_dependencies_and_other_kinds() -> None:
    entry = ShowParser.parse(SHOW, "winget")

    assert entry is not None
    assert (entry.id, entry.name, entry.version) == ("Contoso.Viewer", "Contoso Viewer", "2.0.0")
    assert entry.dependencies == (
        Dependency("Fabrikam.Runtime", "1.5"),
        Dependency("Fabrikam.Codecs"),
    )
    assert entry.others == ("Windows Features",)


def test_show_without_dependencies_has_none() -> None:
    entry = ShowParser.parse(PLAIN)

    assert entry is not None
    assert entry.dependencies == ()
    assert entry.others == ()


def test_show_in_another_language_is_unknown() -> None:
    assert ShowParser.parse("Gefunden: Contoso Viewer (Contoso.Viewer)\n") is None


def test_versions_compare_by_number() -> None:
    assert WinGetVersion.at_least("1.10", "1.9")
    assert WinGetVersion.at_least("2.0.0", "2")
    assert not WinGetVersion.at_least("1.4.9", "1.5")


# Resolving


def test_a_missing_dependency_becomes_an_install_step() -> None:
    resolution = resolve([upgrade()], [VIEWER, RUNTIME])

    assert [(r.package.id, r.action) for r in resolution.extra] == [
        ("Fabrikam.Runtime", Action.INSTALL)
    ]
    assert resolution.extra[0].package.available_version == "1.6.0"
    assert resolution.needs == {"contoso.viewer": ("fabrikam.runtime",)}
    assert not resolution.unknown


def test_an_installed_dependency_at_the_minimum_adds_nothing() -> None:
    runtime = package("Fabrikam.Runtime", installed="1.5.0", available="1.6.0")

    resolution = resolve([upgrade()], [VIEWER, RUNTIME], (runtime,))

    assert resolution.extra == ()
    assert resolution.needs == {}


def test_an_installed_dependency_below_the_minimum_is_installed_again() -> None:
    runtime = package("Fabrikam.Runtime", installed="1.4", available=None)

    resolution = resolve([upgrade()], [VIEWER, RUNTIME], (runtime,))

    assert [r.package.id for r in resolution.extra] == ["Fabrikam.Runtime"]


def test_dependencies_of_dependencies_come_first() -> None:
    viewer = replace(VIEWER, dependencies=(Dependency("Fabrikam.Codecs"),))

    resolution = resolve([upgrade()], [viewer, CODECS, RUNTIME])

    assert {r.package.id for r in resolution.extra} == {"Fabrikam.Codecs", "Fabrikam.Runtime"}
    assert resolution.depth == {"fabrikam.codecs": 1, "fabrikam.runtime": 2}


def test_a_dependency_cycle_ends() -> None:
    runtime = replace(RUNTIME, dependencies=(Dependency("Fabrikam.Codecs"),))
    viewer = replace(VIEWER, dependencies=(Dependency("Fabrikam.Codecs"),))

    resolution = resolve([upgrade()], [viewer, CODECS, runtime])

    assert {r.package.id for r in resolution.extra} == {"Fabrikam.Codecs", "Fabrikam.Runtime"}


def test_an_unreadable_manifest_is_unknown() -> None:
    resolution = resolve([upgrade()], [])

    assert resolution.unknown == {"contoso.viewer"}
    assert resolution.extra == ()


def test_a_dependency_the_catalog_cannot_give_is_unknown() -> None:
    resolution = resolve([upgrade()], [VIEWER])

    assert resolution.unknown == {"contoso.viewer"}
    assert resolution.needs == {}


def test_a_dependency_older_than_the_minimum_in_the_catalog_is_unknown() -> None:
    resolution = resolve([upgrade()], [VIEWER, replace(RUNTIME, version="1.2")])

    assert resolution.unknown == {"contoso.viewer"}


def test_a_selected_dependency_is_linked_not_added() -> None:
    runtime = Request(
        package("Fabrikam.Runtime", installed=None, available="1.6.0"), Action.INSTALL
    )

    resolution = resolve([upgrade(), runtime], [VIEWER, RUNTIME])

    assert resolution.extra == ()
    assert resolution.needs == {"contoso.viewer": ("fabrikam.runtime",)}


def test_removing_a_dependency_in_the_same_run_warns() -> None:
    runtime = Request(package("Fabrikam.Runtime", installed="1.6.0"), Action.UNINSTALL)

    resolution = resolve([upgrade(), runtime], [VIEWER, RUNTIME])

    assert resolution.warnings == ("This run removes Runtime, which Viewer needs.",)
    assert resolution.extra == ()


def test_uninstalls_read_no_manifest() -> None:
    manifests = FakeManifests([VIEWER])
    removal = Request(package("Contoso.Viewer"), Action.UNINSTALL)

    DependencyResolver(manifests, {}).resolve([removal])

    assert manifests.reads == []


# Planning, per route


def plan_for(requests: list[Request], parent: InstallerFacts, runtime: InstallerFacts) -> Plan:
    resolution = resolve(requests, [VIEWER, RUNTIME])
    facts = {"Contoso.Viewer": parent, "Fabrikam.Runtime": runtime}
    return Planner(ElevationRouter()).build(requests, facts, None, resolution)


def test_a_user_parent_skips_dependencies_an_earlier_admin_step_installs() -> None:
    plan = plan_for([upgrade()], USER_FACTS, ADMIN_FACTS)

    runtime, viewer = plan.items
    assert (runtime.package.id, runtime.route, runtime.note) == (
        "Fabrikam.Runtime",
        Route.ADMIN,
        "needed by Viewer",
    )
    assert viewer.needs == (runtime.seq,)
    assert viewer.note == "needs Fabrikam Runtime first"
    assert viewer.skip_dependencies
    assert WingetCommand.run_arguments(viewer)[-5] == "--skip-dependencies"
    assert "--skip-dependencies" not in WingetCommand.run_arguments(runtime)


def test_an_admin_parent_keeps_winget_dependency_handling() -> None:
    plan = plan_for([upgrade()], ADMIN_FACTS, ADMIN_FACTS)

    viewer = plan.items[-1]
    assert viewer.route is Route.ADMIN
    assert viewer.needs == (1,)
    assert not viewer.skip_dependencies, "the broker's arguments do not change"


def test_an_install_parent_follows_its_dependency() -> None:
    viewer = Request(package("Contoso.Viewer", installed=None, available="2.0.0"), Action.INSTALL)

    plan = plan_for([viewer], USER_FACTS, USER_FACTS)

    assert [i.package.id for i in plan.items] == ["Fabrikam.Runtime", "Contoso.Viewer"]


def test_a_user_parent_with_unknown_dependencies_may_prompt() -> None:
    resolution = resolve([upgrade()], [])

    plan = Planner(ElevationRouter()).build(
        [upgrade()], {"Contoso.Viewer": USER_FACTS}, None, resolution
    )

    viewer = plan.items[0]
    assert viewer.decision.may_prompt
    assert viewer.note == "dependencies unknown; may prompt"
    assert not viewer.skip_dependencies


def test_an_admin_parent_with_unknown_dependencies_does_not_prompt() -> None:
    resolution = resolve([upgrade()], [])

    plan = Planner(ElevationRouter()).build(
        [upgrade()], {"Contoso.Viewer": ADMIN_FACTS}, None, resolution
    )

    assert plan.items[0].note is None


def test_windows_features_mean_a_user_parent_may_prompt() -> None:
    viewer = replace(VIEWER, dependencies=(), others=("Windows Features",))
    resolution = resolve([upgrade()], [viewer])

    plan = Planner(ElevationRouter()).build(
        [upgrade()], {"Contoso.Viewer": USER_FACTS}, None, resolution
    )

    assert plan.items[0].note == "needs windows features; may prompt"


# Running


class Runner:
    """Ends chosen seqs with a given result."""

    def __init__(self, results: dict[int, ItemResult] | None = None) -> None:
        self.results = results or {}
        self.ran: list[int] = []

    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,  # noqa: ARG002 - protocol signature
        installer_log: str | None = None,  # noqa: ARG002 - protocol signature
        cancel: CancelToken | None = None,  # noqa: ARG002 - protocol signature
    ) -> ItemResult:
        self.ran.append(item.seq)
        return self.results.get(item.seq, ItemResult(item.seq, ItemStatus.SUCCEEDED))


def chain() -> Plan:
    runtime = item(1, action=Action.INSTALL, pkg=package("Fabrikam.Runtime", name="Runtime"))
    viewer = replace(item(2, pkg=package("Contoso.Viewer")), needs=(1,))
    return Plan((runtime, viewer))


@pytest.mark.parametrize(
    ("result", "why"),
    [
        (ItemResult(1, ItemStatus.FAILED, exit_code=1603), "failed"),
        (ItemResult(1, ItemStatus.SKIPPED), "was skipped"),
        (ItemResult(1, ItemStatus.SUCCEEDED, reboot_required=True), "needs a restart first"),
    ],
)
def test_a_parent_is_skipped_when_its_dependency_did_not_finish(
    result: ItemResult, why: str, progress: ProgressLog
) -> None:
    runner = Runner({1: result})

    summary = Executor(runner).run(chain(), progress, CancelToken())

    assert runner.ran == [1]
    skipped = summary.results[2]
    assert skipped.status is ItemStatus.SKIPPED
    assert skipped.message == f"not run: it needs Runtime, which {why}"


def test_a_parent_runs_after_its_dependency_succeeds(progress: ProgressLog) -> None:
    runner = Runner()

    summary = Executor(runner).run(chain(), progress, CancelToken())

    assert runner.ran == [1, 2]
    assert summary.all_succeeded


def test_a_dependency_step_is_an_ordinary_broker_entry() -> None:
    plan = plan_for([upgrade()], USER_FACTS, ADMIN_FACTS)
    runtime = plan.items[0]

    entry = PlanRules().entry_for(runtime)

    assert entry is not None
    assert entry.to_json() == {
        "seq": 1,
        "op": "install",
        "id": "Fabrikam.Runtime",
        "source": "winget",
    }
    assert set(entry.to_json()) <= ENTRY_KEYS


class Shown:
    """Stands in for subprocess.run of winget show."""

    def __init__(self, text: str, code: int = 0) -> None:
        self.text = text
        self.code = code
        self.commands: list[list[str]] = []

    def __call__(
        self, command: list[str], **_options: object
    ) -> subprocess.CompletedProcess[bytes]:
        self.commands.append(command)
        return subprocess.CompletedProcess(command, self.code, self.text.encode(), b"")


def test_winget_show_is_read_once_per_version(monkeypatch: pytest.MonkeyPatch) -> None:
    shown = Shown(SHOW)
    monkeypatch.setattr(subprocess, "run", shown)
    reader = WingetShow("winget.exe")

    first = reader.read("Contoso.Viewer", "2.0.0", "winget")
    again = reader.read("contoso.viewer", "2.0.0", "winget")

    assert first is not None
    assert again == first
    assert shown.commands == [
        ["winget.exe", "show", "--exact", "--id", "Contoso.Viewer", "--version", "2.0.0",
         "--source", "winget", "--disable-interactivity", "--accept-source-agreements"]
    ]  # fmt: skip


@pytest.mark.parametrize(("text", "code"), [(SHOW, 1), ("nothing", 0), (PLAIN, 0)])
def test_winget_show_that_fails_or_answers_for_another_id_is_unknown(
    monkeypatch: pytest.MonkeyPatch, text: str, code: int
) -> None:
    monkeypatch.setattr(subprocess, "run", Shown(text, code))

    assert WingetShow("winget.exe").read("Contoso.Viewer") is None
