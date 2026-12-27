"""Elevation routing: decide whether each item runs as the user or as admin."""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from wingbay.packages import (
    Action,
    ElevationRequirement,
    InstallerFacts,
    InstallerScope,
    InstallerType,
)
from wingbay.planning.models import Route, RouteDecision, RouteReason

# Installers that never need admin rights on their own.
USER_ONLY_TYPES: Final = frozenset(
    {InstallerType.MSIX, InstallerType.MSSTORE, InstallerType.PORTABLE}
)
# Installer technologies that elevate for a machine-scope install.
MACHINE_TYPES: Final = frozenset(
    {
        InstallerType.MSI,
        InstallerType.WIX,
        InstallerType.BURN,
        InstallerType.EXE,
        InstallerType.INNO,
        InstallerType.NULLSOFT,
    }
)


class UnknownRoutePolicy(StrEnum):
    """Setting ``routing.unknown``: where items without elevation data go."""

    USER = "user"
    ADMIN = "admin"
    ASK = "ask"


class ElevationRouter:
    """Pure classifier from installer facts to a route decision."""

    def __init__(self, unknown: UnknownRoutePolicy = UnknownRoutePolicy.USER) -> None:
        self._unknown = unknown

    @property
    def unknown(self) -> UnknownRoutePolicy:
        """Where a step goes when its installer does not say whether it needs admin rights."""
        return self._unknown

    def classify(self, action: Action, facts: InstallerFacts) -> RouteDecision:
        """Return the route for running ``action`` with the given facts."""
        if action is Action.UNINSTALL:
            return self._uninstall(facts)
        if not facts.has_installer:
            return RouteDecision(
                Route.USER, RouteReason.NO_INSTALLER, can_promote=False, blocked=True
            )
        if facts.is_msstore:
            return RouteDecision(Route.USER, RouteReason.MSSTORE)
        return self._install(facts)

    @staticmethod
    def demote(decision: RouteDecision) -> RouteDecision:
        """Return ``decision`` moved to the user route; it may then prompt."""
        if not decision.is_admin or decision.blocked:
            return decision
        return RouteDecision(Route.USER, RouteReason.DEMOTED, may_prompt=True)

    @staticmethod
    def choose(decision: RouteDecision, route: Route) -> RouteDecision:
        """Route an item without elevation data as the user chose, honouring promotion limits."""
        if decision.blocked or (route is Route.ADMIN and not decision.can_promote):
            return decision
        if route is Route.ADMIN:
            return RouteDecision(Route.ADMIN, RouteReason.CHOSEN_ADMIN)
        return RouteDecision(Route.USER, RouteReason.DEMOTED, may_prompt=True)

    # Internals

    def _install(self, facts: InstallerFacts) -> RouteDecision:
        """Route an install or upgrade."""
        match facts.elevation:
            case ElevationRequirement.ELEVATION_PROHIBITED:
                return RouteDecision(
                    Route.USER, RouteReason.ELEVATION_PROHIBITED, can_promote=False
                )
            case ElevationRequirement.ELEVATION_REQUIRED:
                return RouteDecision(Route.ADMIN, RouteReason.ELEVATION_REQUIRED)
            case ElevationRequirement.ELEVATES_SELF:
                return RouteDecision(Route.ADMIN, RouteReason.ELEVATES_SELF)
            case ElevationRequirement.UNKNOWN:
                pass
        return self._install_unknown(facts)

    def _install_unknown(self, facts: InstallerFacts) -> RouteDecision:
        """Route an install whose manifest gives no elevation requirement."""
        kind = facts.effective_type
        if kind in USER_ONLY_TYPES:
            return RouteDecision(Route.USER, RouteReason.USER_SCOPE)
        if facts.scope is InstallerScope.SYSTEM and kind in MACHINE_TYPES:
            return RouteDecision(Route.ADMIN, RouteReason.MACHINE_SCOPE)
        if facts.scope is InstallerScope.USER:
            return RouteDecision(Route.USER, RouteReason.USER_SCOPE)
        # A scope-less installer upgrading an all-users install stays all-users.
        if facts.installed_scope is InstallerScope.SYSTEM and kind in MACHINE_TYPES:
            return RouteDecision(Route.ADMIN, RouteReason.MACHINE_INSTALL)
        return self._policy()

    def _uninstall(self, facts: InstallerFacts) -> RouteDecision:
        """Route an uninstall from where the package is installed."""
        if facts.is_msstore:
            return RouteDecision(Route.USER, RouteReason.MSSTORE)
        if facts.installed_scope is InstallerScope.SYSTEM:
            return RouteDecision(Route.ADMIN, RouteReason.MACHINE_INSTALL)
        if facts.installed_scope is InstallerScope.USER:
            return RouteDecision(Route.USER, RouteReason.USER_SCOPE)
        if facts.installed_type in USER_ONLY_TYPES:
            return RouteDecision(Route.USER, RouteReason.USER_SCOPE)
        return self._policy()

    def _policy(self) -> RouteDecision:
        """Apply the ``routing.unknown`` setting."""
        match self._unknown:
            case UnknownRoutePolicy.ADMIN:
                return RouteDecision(Route.ADMIN, RouteReason.UNKNOWN_ADMIN)
            case UnknownRoutePolicy.ASK:
                return RouteDecision(
                    Route.USER,
                    RouteReason.UNKNOWN_ASK,
                    may_prompt=True,
                    needs_choice=True,
                )
            case UnknownRoutePolicy.USER:
                pass
        return RouteDecision(Route.USER, RouteReason.UNKNOWN_DEFAULT, may_prompt=True)
