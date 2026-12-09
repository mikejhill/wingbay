"""Turn a selection into a validated, frozen plan."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from wingbay.core.router import ElevationRouter
from wingbay.exceptions import PlanError
from wingbay.models import (
    RUN_ORDER,
    Action,
    InstallerFacts,
    InstallerScope,
    Package,
    Plan,
    PlanItem,
    Route,
    RouteDecision,
)

# Execution and review order: one group per action, as the run order puts them
# (ADR-0016): uninstalls, then installs, then upgrades.
ACTION_ORDER: Final = tuple(action for step in RUN_ORDER if (action := step.action) is not None)


@dataclass(frozen=True, slots=True)
class Request:
    """One selected package and what to do with it."""

    package: Package
    action: Action


class Planner:
    """Build plans: validate requests, route each item, and order the run."""

    def __init__(self, router: ElevationRouter) -> None:
        self._router = router

    def build(
        self,
        requests: Sequence[Request],
        facts: Mapping[str, InstallerFacts],
        overrides: Mapping[str, Route] | None = None,
    ) -> Plan:
        """Return the plan for ``requests``.

        Args:
            requests: Selected packages with their actions, in list order.
            facts: Elevation facts by package id; missing ids count as unknown.
            overrides: Routes the user chose on the Review screen, by package id.

        Raises:
            PlanError: If a package appears twice or an action does not apply.
        """
        self._validate(requests)
        chosen = overrides or {}
        ordered = sorted(requests, key=lambda r: ACTION_ORDER.index(r.action))
        items = tuple(
            self._item(seq, request, facts.get(request.package.id), chosen)
            for seq, request in enumerate(ordered, start=1)
        )
        return Plan(items)

    # Internals

    def _item(
        self,
        seq: int,
        request: Request,
        facts: InstallerFacts | None,
        overrides: Mapping[str, Route],
    ) -> PlanItem:
        """Route one request and freeze it as a plan item."""
        known = facts or InstallerFacts(source=request.package.source)
        decision = self._decide(request, known, overrides.get(request.package.id))
        return PlanItem(
            seq=seq,
            action=request.action,
            package=request.package,
            decision=decision,
            target_version=self._target_version(request),
            scope=self._scope(request, known),
        )

    def _decide(
        self, request: Request, facts: InstallerFacts, override: Route | None
    ) -> RouteDecision:
        """Classify, then apply the user's override within the allowed limits."""
        decision = self._router.classify(request.action, facts)
        if override is None:
            return decision
        if decision.needs_choice:
            return self._router.choose(decision, override)
        if override is Route.USER:
            return self._router.demote(decision)
        return decision

    @staticmethod
    def _target_version(request: Request) -> str | None:
        """Pin upgrades to the version shown on the Review screen."""
        if request.action is Action.UPGRADE:
            return request.package.available_version
        return None

    @staticmethod
    def _scope(request: Request, facts: InstallerFacts) -> InstallerScope:
        """Keep an existing install's scope for upgrades and uninstalls."""
        if request.action is Action.INSTALL:
            return InstallerScope.UNKNOWN
        return facts.installed_scope

    @staticmethod
    def _validate(requests: Sequence[Request]) -> None:
        """Reject duplicates and actions that do not apply to the package."""
        seen: set[str] = set()
        for request in requests:
            package = request.package
            if package.id in seen:
                msg = f"Package {package.id} is selected more than once"
                raise PlanError(msg)
            seen.add(package.id)
            if request.action is Action.UPGRADE and not package.is_upgradable:
                msg = f"Package {package.id} has no upgrade available"
                raise PlanError(msg)
            if request.action is Action.UNINSTALL and not package.is_installed:
                msg = f"Package {package.id} is not installed"
                raise PlanError(msg)
            if request.action is Action.INSTALL and package.source is None:
                msg = f"Package {package.id} has no source to install from"
                raise PlanError(msg)
