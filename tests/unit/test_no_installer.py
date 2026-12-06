"""Packages WinGet has no installer for are caught at Review, not at run time.

Regression for an upgrade that failed with 0x8A150010 (no applicable
installer): the manifest declared no scope, and a strict machine scope made
WinGet reject it although WinGet's own upgrade accepts it.
"""

from __future__ import annotations

from tests.support.builders import ProgressLog, item, package
from wingbay.backend.bridge import BridgeRows
from wingbay.backend.fake import FakeBrokerGateway, FakeCatalog, FakeEntry, FakeRunner, FakeWorld
from wingbay.core.executor import Executor
from wingbay.core.planner import Planner, Request
from wingbay.core.ports import BrokerState, CancelToken
from wingbay.core.router import ElevationRouter
from wingbay.core.service import PackageService
from wingbay.models import (
    Action,
    InstallerFacts,
    InstallerScope,
    InstallerType,
    ItemStatus,
    Plan,
    Route,
    RouteDecision,
    RouteReason,
)

NO_INSTALLER = InstallerFacts(installed_scope=InstallerScope.SYSTEM, has_installer=False)
BLOCKED = RouteDecision(Route.USER, RouteReason.NO_INSTALLER, can_promote=False, blocked=True)


def test_a_facts_row_without_an_installer_is_not_runnable() -> None:
    facts = BridgeRows.facts({"id": "Contoso.Widget", "applicable": False})

    assert facts.has_installer is False


def test_a_facts_row_that_says_nothing_about_installers_stays_runnable() -> None:
    assert BridgeRows.facts({"id": "Contoso.Widget"}).has_installer is True
    assert BridgeRows.facts({"id": "Contoso.Widget", "applicable": None}).has_installer is True


def test_router_blocks_an_upgrade_with_no_installer() -> None:
    decision = ElevationRouter().classify(Action.UPGRADE, NO_INSTALLER)

    assert decision == BLOCKED


def test_router_still_routes_an_uninstall_of_such_a_package() -> None:
    decision = ElevationRouter().classify(Action.UNINSTALL, NO_INSTALLER)

    assert decision.blocked is False
    assert decision.route is Route.ADMIN, "an all-users install is removed as admin"


def test_user_overrides_cannot_unblock_an_item() -> None:
    planner = Planner(ElevationRouter())
    request = Request(package(), Action.UPGRADE)

    for route in Route:
        plan = planner.build([request], {"Contoso.Widget": NO_INSTALLER}, {"Contoso.Widget": route})
        assert plan.items[0].decision.blocked, f"override {route} must not unblock the item"


def test_the_executor_skips_a_blocked_item_and_runs_the_rest() -> None:
    world = FakeWorld.generate(5)
    runner = FakeRunner(world)
    plan = Plan((item(1, decision=BLOCKED), item(2, pkg=package("Contoso.Gadget"))))
    progress = ProgressLog()

    summary = Executor(runner).run(plan, progress, CancelToken())

    assert summary.results[1].status is ItemStatus.SKIPPED
    assert "no installer applies to this PC" in summary.results[1].message
    assert runner.ran == [2], "the blocked item must never reach the runner"


def test_review_explains_blocked_items_and_expects_no_prompt_for_them() -> None:
    world = FakeWorld()
    widget = package()
    world.installed[widget.id] = FakeEntry(widget, NO_INSTALLER)
    service = PackageService(
        FakeCatalog(world), FakeRunner(world), FakeBrokerGateway(world, BrokerState.READY)
    )

    proposal = service.propose([Request(widget, Action.UPGRADE)])

    assert proposal.blocked_note is not None
    assert "Contoso.Widget" in proposal.blocked_note
    assert proposal.expected_prompts == 0


def test_a_scope_less_installer_upgrading_an_all_users_install_routes_to_admin() -> None:
    facts = InstallerFacts(
        installer_type=InstallerType.WIX,
        installed_scope=InstallerScope.SYSTEM,
        installed_type=InstallerType.MSI,
    )

    decision = ElevationRouter().classify(Action.UPGRADE, facts)

    assert (decision.route, decision.reason) == (Route.ADMIN, RouteReason.MACHINE_INSTALL)
