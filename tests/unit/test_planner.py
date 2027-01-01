"""Plan building: validation, ordering, pinning, scope, and overrides."""

from __future__ import annotations

import pytest

from tests.support.builders import package
from wingbay.packages import Action, ElevationRequirement, InstallerFacts, InstallerScope
from wingbay.planning import ElevationRouter, PlanError, Planner, Request, Route, UnknownRoutePolicy
from wingbay.planning.models import Plan, RouteReason

ADMIN_FACTS = InstallerFacts(ElevationRequirement.ELEVATION_REQUIRED, source="winget")


def planner(policy: UnknownRoutePolicy = UnknownRoutePolicy.USER) -> Planner:
    return Planner(ElevationRouter(policy))


def test_items_are_ordered_uninstall_install_upgrade_with_seqs_from_one() -> None:
    requests = [
        Request(package("Contoso.Old"), Action.UPGRADE),
        Request(package("Contoso.New", installed=None), Action.INSTALL),
        Request(package("Contoso.Gone"), Action.UNINSTALL),
    ]

    plan = planner().build(requests, {})

    assert [(i.seq, i.action) for i in plan.items] == [
        (1, Action.UNINSTALL),
        (2, Action.INSTALL),
        (3, Action.UPGRADE),
    ]


def test_list_order_is_kept_within_an_action() -> None:
    requests = [Request(package(f"Contoso.P{n}"), Action.UPGRADE) for n in (3, 1, 2)]

    plan = planner().build(requests, {})

    assert [i.package.id for i in plan.items] == ["Contoso.P3", "Contoso.P1", "Contoso.P2"]


def test_upgrades_are_pinned_to_the_reviewed_version() -> None:
    plan = planner().build([Request(package(available="9.9.9"), Action.UPGRADE)], {})

    assert plan.items[0].target_version == "9.9.9"


@pytest.mark.parametrize("action", [Action.INSTALL, Action.UNINSTALL])
def test_only_upgrades_pin_a_version(action: Action) -> None:
    pkg = package(installed=None if action is Action.INSTALL else "1.0")

    plan = planner().build([Request(pkg, action)], {})

    assert plan.items[0].target_version is None


def test_upgrades_keep_the_installed_scope() -> None:
    facts = {"Contoso.Widget": InstallerFacts(installed_scope=InstallerScope.USER)}

    plan = planner().build([Request(package(), Action.UPGRADE)], facts)

    assert plan.items[0].scope is InstallerScope.USER


def test_installs_leave_scope_to_winget() -> None:
    facts = {"Contoso.Widget": InstallerFacts(installed_scope=InstallerScope.SYSTEM)}

    plan = planner().build([Request(package(installed=None), Action.INSTALL)], facts)

    assert plan.items[0].scope is InstallerScope.UNKNOWN


def test_missing_facts_route_as_unknown() -> None:
    plan = planner(UnknownRoutePolicy.ADMIN).build([Request(package(), Action.UPGRADE)], {})

    assert plan.items[0].decision.reason is RouteReason.UNKNOWN_ADMIN


def test_missing_facts_still_honor_the_store_source() -> None:
    pkg = package(source="msstore")

    plan = planner(UnknownRoutePolicy.ADMIN).build([Request(pkg, Action.UPGRADE)], {})

    assert plan.items[0].decision.reason is RouteReason.MSSTORE


def test_user_override_demotes_an_admin_item() -> None:
    facts = {"Contoso.Widget": ADMIN_FACTS}

    plan = planner().build(
        [Request(package(), Action.UPGRADE)], facts, {"Contoso.Widget": Route.USER}
    )

    assert plan.items[0].decision.reason is RouteReason.DEMOTED


def test_admin_override_cannot_promote_a_known_user_item() -> None:
    facts = {"Contoso.Widget": InstallerFacts(scope=InstallerScope.USER)}

    plan = planner().build(
        [Request(package(), Action.UPGRADE)], facts, {"Contoso.Widget": Route.ADMIN}
    )

    assert plan.items[0].route is Route.USER


def test_override_resolves_an_open_choice() -> None:
    plan = planner(UnknownRoutePolicy.ASK).build(
        [Request(package(), Action.UPGRADE)], {}, {"Contoso.Widget": Route.ADMIN}
    )

    assert (plan.items[0].route, plan.needs_choice) == (Route.ADMIN, ())


def test_ask_policy_leaves_items_needing_a_choice() -> None:
    plan = planner(UnknownRoutePolicy.ASK).build([Request(package(), Action.UPGRADE)], {})

    assert len(plan.needs_choice) == 1


@pytest.mark.parametrize(
    ("request_", "message"),
    [
        (Request(package(available=None), Action.UPGRADE), "no upgrade available"),
        (Request(package(installed=None), Action.UNINSTALL), "not installed"),
        (Request(package(installed=None, source=None), Action.INSTALL), "no source"),
    ],
)
def test_actions_that_do_not_apply_are_rejected(request_: Request, message: str) -> None:
    with pytest.raises(PlanError, match=message):
        planner().build([request_], {})


def test_a_package_selected_twice_is_rejected() -> None:
    pkg = package()

    with pytest.raises(PlanError, match="more than once"):
        planner().build([Request(pkg, Action.UPGRADE), Request(pkg, Action.UNINSTALL)], {})


def test_an_uninstall_may_repeat_a_package_only_with_different_versions() -> None:
    def plan(*versions: str | None) -> Plan:
        requests = [Request(package(), Action.UNINSTALL, v) for v in versions]
        return Planner(ElevationRouter()).build(requests, {})

    assert [i.target_version for i in plan("2.0", "1.0").items] == ["2.0", "1.0"]
    assert [i.title for i in plan("2.0", "1.0").items] == ["Widget 2.0", "Widget 1.0"]
    for versions in (("1.0", "1.0"), (None, "1.0"), ("1.0", None), (None, None)):
        with pytest.raises(PlanError, match="more than once"):
            plan(*versions)
