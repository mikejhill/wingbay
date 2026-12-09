"""Use cases shared by the TUI and the CLI: list, search, plan, and run."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from wingbay.core.executor import Executor
from wingbay.core.pins import Pin, PinKind, PinOutcome, PinRules
from wingbay.core.planner import Planner, Request
from wingbay.core.ports import (
    BrokerGateway,
    BrokerState,
    CancelToken,
    PackageCatalog,
    PackageRunner,
    PinStore,
    ProgressSink,
    RunJournal,
)
from wingbay.core.router import ElevationRouter
from wingbay.exceptions import CatalogError, PinError
from wingbay.models import (
    Action,
    InstallerFacts,
    Package,
    PackageDetails,
    Plan,
    PlanItem,
    Privilege,
    Route,
    RunSummary,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Proposal:
    """A plan for review, with anything the user should know about it."""

    plan: Plan
    warnings: tuple[str, ...] = ()
    broker: BrokerState = BrokerState.NOT_INSTALLED
    requests: tuple[Request, ...] = ()
    facts: Mapping[str, InstallerFacts] = field(default_factory=dict[str, InstallerFacts])
    overrides: Mapping[str, Route] = field(default_factory=dict[str, Route])
    brokered: frozenset[int] = frozenset()

    @property
    def broker_ready(self) -> bool:
        """True when admin items will share one UAC prompt."""
        return self.broker is BrokerState.READY

    @property
    def unbrokered(self) -> tuple[PlanItem, ...]:
        """Admin items that prompt on their own although the broker is ready."""
        if not self.broker_ready:
            return ()
        return tuple(i for i in self.plan.admin_items if i.seq not in self.brokered)

    @property
    def broker_note(self) -> str | None:
        """Explain admin items that will prompt on their own, if any."""
        alone = self.unbrokered
        if not alone:
            return None
        ids = ", ".join(i.package.id for i in alone)
        return (
            f"{len(alone)} admin item(s) are outside the broker's sources and will "
            f"each show their own UAC prompt: {ids}."
        )

    @property
    def blocked_note(self) -> str | None:
        """Explain items WinGet has no installer for, if any."""
        blocked = self.plan.blocked_items
        if not blocked:
            return None
        ids = ", ".join(i.package.id for i in blocked)
        return (
            f"{len(blocked)} item(s) have no installer for this PC (scope, architecture, "
            f"or installer type) and will be skipped: {ids}."
        )

    @property
    def expected_prompts(self) -> int:
        """UAC prompts the run should cause."""
        return self.plan.expected_prompts(brokered=len(self.brokered))


@dataclass(slots=True)
class PackageService:
    """Coordinate the catalog, planner, and executor behind one interface."""

    catalog: PackageCatalog
    runner: PackageRunner
    broker: BrokerGateway | None = None
    router: ElevationRouter = field(default_factory=ElevationRouter)
    # Makes a fresh journal for each run; None keeps no logs.
    journal: Callable[[], RunJournal] | None = None
    # WinGet's pins; None where pins are not available.
    pin_store: PinStore | None = None

    def installed(self) -> list[Package]:
        """Return installed packages sorted by name, with pins marked.

        WinGet hides updates for pinned packages; a pinned package shows the
        newest catalog version as its update, so every available update is
        listed. Without readable pins the list is returned as the catalog
        reports it.
        """
        packages = self.catalog.installed()
        pinned = self._pinned_ids()
        if pinned:
            packages = [self._with_pin(p) if p.id.casefold() in pinned else p for p in packages]
        return sorted(packages, key=PackageOrder.key)

    def search(self, query: str) -> list[Package]:
        """Return catalog packages matching ``query``, sorted by name."""
        return sorted(self.catalog.search(query), key=PackageOrder.key)

    def search_remote(self, query: str) -> list[Package]:
        """Return network-source packages matching ``query`` (msstore), sorted by name."""
        return sorted(self.catalog.search_remote(query), key=PackageOrder.key)

    def versions(self, packages: Sequence[Package]) -> dict[str, str]:
        """Return the version an install would get, keyed by package id; empty on failure."""
        try:
            return self.catalog.versions(packages)
        except CatalogError as err:
            logger.info("Catalog versions unavailable: %s", err)
            return {}

    def details(self, package: Package) -> PackageDetails:
        """Return what ``package`` is.

        Raises:
            CatalogError: If the catalog cannot be read.
        """
        return self.catalog.details(package)

    def broker_state(self) -> BrokerState:
        """Return the broker state, or NOT_INSTALLED when there is no gateway."""
        if self.broker is None:
            return BrokerState.NOT_INSTALLED
        return self.broker.state()

    def privileges(self, action: Action, packages: Sequence[Package]) -> dict[str, Privilege]:
        """Return whether ``action`` needs administrator rights, per package id.

        Packages without facts are left out; the lists show them as unknown.
        """
        try:
            facts = self.catalog.facts(action, packages)
        except CatalogError as err:
            logger.info("Elevation facts unavailable for the %s list: %s", action, err)
            return {}
        return {
            package_id: Privilege.of(self.router.classify(action, found))
            for package_id, found in facts.items()
        }

    def propose(
        self, requests: Sequence[Request], overrides: Mapping[str, Route] | None = None
    ) -> Proposal:
        """Read elevation facts and build the plan for ``requests``.

        Missing facts never block a plan: those items route as unknown.

        Raises:
            PlanError: If the requests cannot form a valid plan.
        """
        facts: dict[str, InstallerFacts] = {}
        warnings: list[str] = []
        for action in Action:
            packages = [r.package for r in requests if r.action is action]
            if not packages:
                continue
            try:
                facts.update(self.catalog.facts(action, packages))
            except CatalogError as err:
                logger.warning("Elevation facts unavailable for %s: %s", action, err)
                warnings.append(f"No elevation data for {action} items ({err}).")
        chosen = dict(overrides or {})
        plan = Planner(self.router).build(requests, facts, chosen)
        state = self.broker_state()
        return Proposal(
            plan,
            tuple(warnings),
            state,
            tuple(requests),
            facts,
            chosen,
            self._brokered(plan, state),
        )

    def revise(self, proposal: Proposal, overrides: Mapping[str, Route]) -> Proposal:
        """Rebuild ``proposal`` with new route choices, reusing its facts."""
        chosen = dict(overrides)
        plan = Planner(self.router).build(proposal.requests, proposal.facts, chosen)
        return Proposal(
            plan,
            proposal.warnings,
            proposal.broker,
            proposal.requests,
            proposal.facts,
            chosen,
            self._brokered(plan, proposal.broker),
        )

    def _brokered(self, plan: Plan, state: BrokerState) -> frozenset[int]:
        """Return the admin item seqs the broker will run."""
        if self.broker is None or state is not BrokerState.READY:
            return frozenset()
        return frozenset(i.seq for i in plan.admin_items if self.broker.can_run(i))

    def pins(self) -> list[Pin]:
        """Return every pin, sorted by package id.

        Raises:
            PinError: If pins are unavailable or cannot be read.
        """
        return sorted(self._pins().pins(), key=lambda pin: pin.package_id.casefold())

    def pin(
        self, packages: Sequence[Package], kind: PinKind, version: str | None = None
    ) -> list[PinOutcome]:
        """Pin each package; every request is validated before any runs.

        Raises:
            PinError: If pins are unavailable or a request is invalid.
        """
        store = self._pins()
        for package in packages:
            PinRules.check(package, kind, version)
        return [store.add(package, kind, version) for package in packages]

    def unpin(self, pins: Sequence[Pin]) -> list[PinOutcome]:
        """Remove each pin; every request is validated before any runs.

        Raises:
            PinError: If pins are unavailable or a request is invalid.
        """
        store = self._pins()
        for pin in pins:
            PinRules.check_package(pin.package_id, pin.source)
        return [store.remove(pin) for pin in pins]

    def _pinned_ids(self) -> frozenset[str]:
        """Ids of pinned packages, case-folded; empty when pins cannot be read."""
        if self.pin_store is None:
            return frozenset()
        try:
            return frozenset(pin.package_id.casefold() for pin in self.pin_store.pins())
        except PinError as err:
            logger.info("Pins unavailable for the installed list: %s", err)
            return frozenset()

    @staticmethod
    def _with_pin(package: Package) -> Package:
        """Mark ``package`` pinned and show the update WinGet hid."""
        available = package.available_version or package.newer_version
        return replace(package, pinned=True, available_version=available)

    def _pins(self) -> PinStore:
        if self.pin_store is None:
            msg = "Pins are not available here"
            raise PinError(msg)
        return self.pin_store

    def run(self, plan: Plan, progress: ProgressSink, cancel: CancelToken) -> RunSummary:
        """Run ``plan`` and return its summary, keeping logs when a journal is set."""
        journal = self.journal() if self.journal is not None else None
        return Executor(self.runner, self.broker).run(plan, progress, cancel, journal)


class PackageOrder:
    """Stable display order for package lists."""

    @staticmethod
    def key(package: Package) -> tuple[str, str]:
        """Sort by name, then id, ignoring case."""
        return (package.name.casefold(), package.id.casefold())
