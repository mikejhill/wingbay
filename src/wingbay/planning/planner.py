"""Turn a selection into a validated, frozen plan."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Final

from wingbay.packages import Action, InstallerFacts, InstallerScope, Package
from wingbay.planning.errors import PlanError
from wingbay.planning.models import RUN_ORDER, Plan, PlanItem, Route, RouteDecision
from wingbay.planning.router import ElevationRouter

# Execution and review order: one group per action, as the run order puts them
# (ADR-0016): uninstalls, then installs, then upgrades.
ACTION_ORDER: Final = tuple(action for step in RUN_ORDER if (action := step.action) is not None)


@dataclass(frozen=True, slots=True)
class Request:
    """One selected package and what to do with it."""

    package: Package
    action: Action
    # The one installed version to remove, when a package has several (ADR-0035).
    version: str | None = None


@dataclass(frozen=True, slots=True)
class Resolution:
    """The dependency steps a plan adds, and what each step needs."""

    # Installs to add, one per missing dependency.
    extra: tuple[Request, ...] = ()
    # Package id to the ids of the steps it needs, by casefolded id.
    needs: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    # How far below a selected package each dependency step sits (1 = direct).
    depth: Mapping[str, int] = field(default_factory=dict[str, int])
    # Packages whose dependencies could not be read or planned.
    unknown: frozenset[str] = frozenset()
    # Packages that also need Windows features or other things Wingbay cannot plan.
    others: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    warnings: tuple[str, ...] = ()

    @staticmethod
    def fold(package_id: str) -> str:
        """The key ids are compared by, as WinGet compares them."""
        return package_id.casefold()


class Planner:
    """Build plans: validate requests, route each item, and order the run."""

    def __init__(self, router: ElevationRouter) -> None:
        self._router = router

    def build(
        self,
        requests: Sequence[Request],
        facts: Mapping[str, InstallerFacts],
        overrides: Mapping[str, Route] | None = None,
        dependencies: Resolution | None = None,
    ) -> Plan:
        """Return the plan for ``requests``.

        Args:
            requests: Selected packages with their actions, in list order.
            facts: Elevation facts by package id; missing ids count as unknown.
            overrides: Routes the user chose on the Review screen, by package id.
            dependencies: Dependency steps to add, and what each step needs (ADR-0022).

        Raises:
            PlanError: If a package appears twice or an action does not apply.
        """
        every = [*requests, *(dependencies.extra if dependencies is not None else ())]
        self._validate(every)
        chosen = overrides or {}
        depth = dependencies.depth if dependencies is not None else {}
        order = sorted(
            range(len(every)),
            key=lambda i: (
                ACTION_ORDER.index(every[i].action),
                -depth.get(every[i].package.id.casefold(), 0),
                i,
            ),
        )
        items = tuple(
            self._item(seq, every[i], facts.get(every[i].package.id), chosen)
            for seq, i in enumerate(order, start=1)
        )
        if dependencies is not None:
            items = DependencyLinks(dependencies).apply(items)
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
        if decision.is_unknown:
            return self._router.choose(decision, override)
        if override is Route.USER:
            return self._router.demote(decision)
        return decision

    @staticmethod
    def _target_version(request: Request) -> str | None:
        """Pin upgrades to the version Review shows, and uninstalls to the version chosen."""
        if request.action is Action.UPGRADE:
            return request.package.available_version
        return request.version if request.action is Action.UNINSTALL else None

    @staticmethod
    def _scope(request: Request, facts: InstallerFacts) -> InstallerScope:
        """Keep an existing install's scope for upgrades and uninstalls."""
        if request.action is Action.INSTALL:
            return InstallerScope.UNKNOWN
        return facts.installed_scope

    @staticmethod
    def _validate(requests: Sequence[Request]) -> None:
        """Reject duplicates and actions that do not apply to the package."""
        # The versions each package was seen with; only uninstalls that name one may repeat.
        seen: dict[str, set[str | None]] = {}
        for request in requests:
            package = request.package
            earlier = seen.setdefault(package.id, set())
            if earlier and (None in earlier or request.version in {None, *earlier}):
                msg = f"Package {package.id} is selected more than once"
                raise PlanError(msg)
            earlier.add(request.version)
            if request.action is Action.UPGRADE and not package.is_upgradable:
                msg = f"Package {package.id} has no upgrade available"
                raise PlanError(msg)
            if request.action is Action.UNINSTALL and not package.is_installed:
                msg = f"Package {package.id} is not installed"
                raise PlanError(msg)
            if request.action is Action.INSTALL and package.source is None:
                msg = f"Package {package.id} has no source to install from"
                raise PlanError(msg)


class DependencyLinks:
    """Tie each plan item to the dependency steps it needs, and say so (ADR-0022)."""

    def __init__(self, resolution: Resolution) -> None:
        self._resolution = resolution

    def apply(self, items: tuple[PlanItem, ...]) -> tuple[PlanItem, ...]:
        """The items with their needs, notes, and dependency flags filled in."""
        by_id = {item.package.id.casefold(): item for item in items}
        parents: dict[str, list[str]] = {}
        for parent, needed in self._resolution.needs.items():
            for key in needed:
                if parent in by_id:
                    parents.setdefault(key, []).append(by_id[parent].package.name)
        return tuple(self._linked(item, by_id, parents) for item in items)

    def _linked(
        self, item: PlanItem, by_id: Mapping[str, PlanItem], parents: Mapping[str, list[str]]
    ) -> PlanItem:
        key = item.package.id.casefold()
        needed = [by_id[k] for k in self._resolution.needs.get(key, ()) if k in by_id]
        ahead = tuple(n.seq for n in needed if n.seq < item.seq)
        unordered = len(ahead) < len(needed)
        notes: list[str] = []
        if key in parents:
            notes.append(f"needed by {', '.join(dict.fromkeys(parents[key]))}")
        if ahead:
            names = ", ".join(n.package.name for n in needed if n.seq < item.seq)
            notes.append(f"needs {names} first")
        decision = item.decision
        user = decision.route is Route.USER and not decision.blocked
        doubt = None
        if key in self._resolution.unknown or unordered:
            doubt = "dependencies unknown"
        elif key in self._resolution.others:
            others = ", ".join(self._resolution.others[key]).lower()
            doubt = f"needs {others.replace('windows', 'Windows')}"
        if doubt is not None and user and item.action is not Action.UNINSTALL:
            notes.append(f"{doubt}; may prompt")
            decision = replace(decision, may_prompt=True)
        elif doubt is not None and key in self._resolution.others and not decision.blocked:
            # As administrator WinGet turns the feature on itself, without a prompt.
            notes.append(doubt)
        return replace(
            item,
            decision=decision,
            needs=ahead,
            note="; ".join(notes) or None,
            skip_dependencies=user and bool(ahead) and doubt is None,
        )
