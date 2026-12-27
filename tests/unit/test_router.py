"""Every routing rule, one row per behavior."""

from __future__ import annotations

import pytest

from wingbay.packages import (
    Action,
    ElevationRequirement,
    InstallerFacts,
    InstallerScope,
    InstallerType,
)
from wingbay.planning import ElevationRouter, Route, UnknownRoutePolicy
from wingbay.planning.models import RouteDecision, RouteReason

E = ElevationRequirement
S = InstallerScope
T = InstallerType

INSTALL_ROWS = [
    # (elevation, scope, type, nested, expected route, expected reason)
    (E.ELEVATION_PROHIBITED, S.SYSTEM, T.MSI, T.UNKNOWN, Route.USER, RouteReason.ELEVATION_PROHIBITED),  # noqa: E501 - one table row per line
    (E.ELEVATION_REQUIRED, S.USER, T.EXE, T.UNKNOWN, Route.ADMIN, RouteReason.ELEVATION_REQUIRED),
    (E.ELEVATES_SELF, S.UNKNOWN, T.INNO, T.UNKNOWN, Route.ADMIN, RouteReason.ELEVATES_SELF),
    (E.UNKNOWN, S.SYSTEM, T.MSIX, T.UNKNOWN, Route.USER, RouteReason.USER_SCOPE),
    (E.UNKNOWN, S.UNKNOWN, T.PORTABLE, T.UNKNOWN, Route.USER, RouteReason.USER_SCOPE),
    (E.UNKNOWN, S.UNKNOWN, T.ZIP, T.PORTABLE, Route.USER, RouteReason.USER_SCOPE),
    (E.UNKNOWN, S.SYSTEM, T.ZIP, T.MSI, Route.ADMIN, RouteReason.MACHINE_SCOPE),
    (E.UNKNOWN, S.SYSTEM, T.EXE, T.UNKNOWN, Route.ADMIN, RouteReason.MACHINE_SCOPE),
    (E.UNKNOWN, S.SYSTEM, T.NULLSOFT, T.UNKNOWN, Route.ADMIN, RouteReason.MACHINE_SCOPE),
    (E.UNKNOWN, S.SYSTEM, T.WIX, T.UNKNOWN, Route.ADMIN, RouteReason.MACHINE_SCOPE),
    (E.UNKNOWN, S.USER, T.EXE, T.UNKNOWN, Route.USER, RouteReason.USER_SCOPE),
    (E.UNKNOWN, S.UNKNOWN, T.EXE, T.UNKNOWN, Route.USER, RouteReason.UNKNOWN_DEFAULT),
    (E.UNKNOWN, S.SYSTEM, T.UNKNOWN, T.UNKNOWN, Route.USER, RouteReason.UNKNOWN_DEFAULT),
]  # fmt: skip


@pytest.mark.parametrize(("elevation", "scope", "kind", "nested", "route", "reason"), INSTALL_ROWS)
@pytest.mark.parametrize("action", [Action.INSTALL, Action.UPGRADE])
def test_install_and_upgrade_rows(  # noqa: PLR0913, PLR0917 - one table row per case
    action: Action,
    elevation: ElevationRequirement,
    scope: InstallerScope,
    kind: InstallerType,
    nested: InstallerType,
    route: Route,
    reason: RouteReason,
) -> None:
    facts = InstallerFacts(elevation, scope, kind, nested, source="winget")

    decision = ElevationRouter().classify(action, facts)

    assert (decision.route, decision.reason) == (route, reason), facts


UNINSTALL_ROWS = [
    (S.SYSTEM, T.MSIX, Route.ADMIN, RouteReason.MACHINE_INSTALL),
    (S.USER, T.MSI, Route.USER, RouteReason.USER_SCOPE),
    (S.UNKNOWN, T.MSIX, Route.USER, RouteReason.USER_SCOPE),
    (S.UNKNOWN, T.PORTABLE, Route.USER, RouteReason.USER_SCOPE),
    (S.UNKNOWN, T.EXE, Route.USER, RouteReason.UNKNOWN_DEFAULT),
]


@pytest.mark.parametrize(("installed_scope", "installed_type", "route", "reason"), UNINSTALL_ROWS)
def test_uninstall_rows(
    installed_scope: InstallerScope,
    installed_type: InstallerType,
    route: Route,
    reason: RouteReason,
) -> None:
    facts = InstallerFacts(installed_scope=installed_scope, installed_type=installed_type)

    decision = ElevationRouter().classify(Action.UNINSTALL, facts)

    assert (decision.route, decision.reason) == (route, reason)


@pytest.mark.parametrize("action", list(Action))
def test_store_packages_always_run_as_user(action: Action) -> None:
    facts = InstallerFacts(E.ELEVATION_REQUIRED, installed_scope=S.SYSTEM, source="MSStore")

    decision = ElevationRouter().classify(action, facts)

    assert (decision.route, decision.reason) == (Route.USER, RouteReason.MSSTORE)


def test_prohibited_installers_cannot_be_promoted() -> None:
    decision = ElevationRouter().classify(Action.UPGRADE, InstallerFacts(E.ELEVATION_PROHIBITED))

    assert not decision.can_promote


@pytest.mark.parametrize(
    ("policy", "route", "reason", "needs_choice"),
    [
        (UnknownRoutePolicy.USER, Route.USER, RouteReason.UNKNOWN_DEFAULT, False),
        (UnknownRoutePolicy.ADMIN, Route.ADMIN, RouteReason.UNKNOWN_ADMIN, False),
        (UnknownRoutePolicy.ASK, Route.USER, RouteReason.UNKNOWN_ASK, True),
    ],
)
@pytest.mark.parametrize("action", list(Action))
def test_unknown_policy_applies_when_nothing_is_known(
    action: Action,
    policy: UnknownRoutePolicy,
    route: Route,
    reason: RouteReason,
    needs_choice: bool,
) -> None:
    decision = ElevationRouter(policy).classify(action, InstallerFacts())

    assert (decision.route, decision.reason, decision.needs_choice) == (route, reason, needs_choice)


def test_unknown_user_route_warns_it_may_prompt() -> None:
    decision = ElevationRouter().classify(Action.INSTALL, InstallerFacts())

    assert decision.may_prompt


def test_demote_moves_admin_to_user_and_may_prompt() -> None:
    admin = RouteDecision(Route.ADMIN, RouteReason.ELEVATION_REQUIRED)

    demoted = ElevationRouter.demote(admin)

    assert (demoted.route, demoted.reason, demoted.may_prompt) == (
        Route.USER,
        RouteReason.DEMOTED,
        True,
    )


def test_demote_leaves_user_items_alone() -> None:
    user = RouteDecision(Route.USER, RouteReason.USER_SCOPE)

    assert ElevationRouter.demote(user) is user


@pytest.mark.parametrize(
    ("route", "expected"),
    [(Route.ADMIN, RouteReason.CHOSEN_ADMIN), (Route.USER, RouteReason.DEMOTED)],
)
def test_choose_resolves_an_open_choice(route: Route, expected: RouteReason) -> None:
    ask = ElevationRouter(UnknownRoutePolicy.ASK).classify(Action.INSTALL, InstallerFacts())

    chosen = ElevationRouter.choose(ask, route)

    assert (chosen.route, chosen.reason, chosen.needs_choice) == (route, expected, False)


def test_choose_never_promotes_what_must_not_elevate() -> None:
    prohibited = RouteDecision(Route.USER, RouteReason.ELEVATION_PROHIBITED, can_promote=False)

    assert ElevationRouter.choose(prohibited, Route.ADMIN) is prohibited
