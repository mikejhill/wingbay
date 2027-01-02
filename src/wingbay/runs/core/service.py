"""Use cases shared by the TUI and the CLI: list, search, plan, and run."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Final

from wingbay.history import HistoryEntry, HistoryStore
from wingbay.packages import (
    Action,
    CatalogError,
    DependencyReader,
    InstallerFacts,
    Package,
    PackageCatalog,
    PackageDetails,
    ReleaseHistory,
    ReleaseNotes,
)
from wingbay.pins import Pin, PinCommand, PinError, PinKind, PinOutcome, PinRules, PinStore
from wingbay.planning import (
    DependencyResolver,
    ElevationRouter,
    PinRequest,
    Plan,
    PlanError,
    PlanItem,
    Planner,
    Privilege,
    QueueCheck,
    Request,
    Resolution,
    Route,
    RouteReason,
    Step,
)
from wingbay.risks import (
    Acknowledgements,
    RiskySetting,
    SettingsProbe,
    SettingsUnreadableError,
)
from wingbay.runs.core.confirmation import Confirmation
from wingbay.runs.core.denials import UpgradeDenials
from wingbay.runs.core.executor import (
    BrokerFallback,
    BrokerLost,
    Executor,
    OpenedBroker,
    RunningCheck,
)
from wingbay.runs.core.models import (
    CancelToken,
    ItemResult,
    ItemStatus,
    PinStepResult,
    Progress,
    ProgressSink,
    RunSummary,
)
from wingbay.runs.core.path_notes import PathNotes
from wingbay.runs.core.ports import (
    BrokerGateway,
    BrokerProblem,
    BrokerState,
    InstalledState,
    InstallerGate,
    PackageProcesses,
    PackageRunner,
    RestartState,
    RunJournal,
)
from wingbay.runs.core.reads import KnownFacts, RecentManifests, RecentReads
from wingbay.shared import AppError, CommandLine, DisplayText

# The acknowledgement name of the notice shown before the first run (UX-41).
INSTALLER_NOTICE: Final = "InstallerNotice"
logger = logging.getLogger(__name__)

# Why a run skips a step whose earlier step did not succeed.
UNPIN_FAILED: Final = "the unpin before it failed, so the upgrade was skipped"
INSTALL_FAILED: Final = "the install did not succeed, so there is nothing to pin"
CANCELLED: Final = "cancelled before start"
BROKER_NOT_USED: Final = "Broker not used ({reason}); admin items prompt one by one."
OUTDATED_BROKER: Final = BrokerProblem(
    "the installed broker does not match this version of Wingbay",
    "To fix it, replace it (one UAC prompt):\n  wingbay broker install",
)
RESTART_PENDING: Final = (
    "Windows is waiting for a restart. Some installers refuse to run until then, so restart "
    "before this run if you can."
)
# How many packages have their installed versions read at once.
VERSION_READERS: Final = 4
PinSink = Callable[[PinStepResult], None]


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
    # Pins to remove before the plan's first item, and pins to add after its last.
    unpins: tuple[Pin, ...] = ()
    pins: tuple[PinRequest, ...] = ()
    # Why the installed broker cannot run this plan, when it cannot.
    broker_problem: BrokerProblem | None = None
    # Risky WinGet settings that are on and that the user has not accepted yet.
    risks: tuple[RiskySetting, ...] = ()
    # Dependency steps the plan adds, and what each step needs (ADR-0022).
    dependencies: Resolution | None = None
    # Packages to uninstall that have several versions installed, by id; the user
    # chooses which versions to remove before the run (ADR-0038).
    several: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])

    @property
    def steps(self) -> int:
        """Every step the run takes: pin changes and plan items."""
        return len(self.unpins) + len(self.plan) + len(self.pins)

    @property
    def is_empty(self) -> bool:
        """True when nothing would run."""
        return self.steps == 0

    @property
    def broker_ready(self) -> bool:
        """True when admin items will share one UAC prompt."""
        return self.broker is BrokerState.READY and self.broker_problem is None

    @property
    def needs_fallback(self) -> bool:
        """True when admin items would run without a broker the user installed."""
        return self.broker_problem is not None and bool(self.plan.admin_items)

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
        blocked = self._blocked(denied=False)
        if not blocked:
            return None
        ids = ", ".join(i.package.id for i in blocked)
        return (
            f"{len(blocked)} item(s) have no installer for this PC (scope, architecture, "
            f"or installer type) and will be skipped: {ids}."
        )

    @property
    def denied_note(self) -> str | None:
        """Explain upgrades the publisher does not let WinGet run, if any (ADR-0030)."""
        denied = self._blocked(denied=True)
        if not denied:
            return None
        ids = ", ".join(i.package.id for i in denied)
        return (
            f"{len(denied)} upgrade(s) will be skipped because the publisher does not let "
            f"WinGet run them: {ids}. Use the publisher's own updater, or pin them (p)."
        )

    @property
    def versions_note(self) -> str | None:
        """Name the packages with several installed versions, if any (ADR-0038)."""
        if not self.several:
            return None
        names = "; ".join(f"{key}: {', '.join(found)}" for key, found in self.several.items())
        listed = DisplayText.clean(names)
        return f"Several versions are installed; choose which to uninstall. {listed}."

    @property
    def notes(self) -> tuple[str, ...]:
        """What Review and the CLI say about steps that will be skipped or prompt."""
        found = (self.blocked_note, self.denied_note, self.versions_note, self.broker_note)
        return tuple(note for note in found if note is not None)

    def _blocked(self, *, denied: bool) -> list[PlanItem]:
        """The skipped items that the publisher denies, or the ones without an installer."""
        return [
            i
            for i in self.plan.blocked_items
            if (i.decision.reason is RouteReason.UPGRADE_DENIED) is denied
        ]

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
    # Risky WinGet settings, and the ones the user accepted; None checks nothing.
    settings_probe: SettingsProbe | None = None
    acknowledgements: Acknowledgements | None = None
    # Every step that ran, kept across runs; None keeps none.
    history_store: HistoryStore | None = None
    # Whether Windows Installer is busy; each step waits for it (ADR-0021).
    installer_gate: InstallerGate | None = None
    # Reads manifests for dependencies to install first (ADR-0022) and for the
    # site an installer comes from (ADR-0042).
    dependency_reader: DependencyReader | None = None
    # Programs running from portable packages' folders; None checks nothing.
    processes: PackageProcesses | None = None
    # Confirms that an uninstalled package is gone; None takes WinGet's word.
    installed_state: InstalledState | None = None
    # Whether Windows waits for a restart; None checks nothing.
    restart_state: RestartState | None = None
    _installed_now: dict[str, Package] | None = field(default=None, init=False, repr=False)
    # What was read lately for a plan, and the facts of the current list (ADR-0044).
    _reads: RecentReads = field(default_factory=RecentReads, init=False, repr=False)
    _facts: KnownFacts = field(default_factory=KnownFacts, init=False, repr=False)
    # The local time, for history entries.
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(tz=UTC).astimezone())

    def installed(self) -> list[Package]:
        """Return installed packages sorted by name, with pins marked.

        WinGet hides updates for pinned packages; a pinned package shows the
        newest catalog version as its update, so every available update is
        listed. Without readable pins the list is returned as the catalog
        reports it.
        """
        packages = self.catalog.installed()
        self._forget_reads()
        self._installed_now = {p.id.casefold(): p for p in packages}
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

    def release_history(self, package: Package) -> Iterator[ReleaseHistory]:
        """Yield what an upgrade of ``package`` changes, one more version each time.

        A package with no update gets the notes of its current version.

        Raises:
            CatalogError: If the catalog cannot be read.
        """
        versions: tuple[str | None, ...] = (ReleaseHistory.target(package),)
        if ReleaseHistory.skips_versions(package):
            versions = ReleaseHistory.between(package, self.catalog.releases(package))
        older = max(0, len(versions) - ReleaseHistory.LIMIT)
        found: list[ReleaseNotes] = []
        for version in versions[: ReleaseHistory.LIMIT]:
            found.append(self.catalog.release_notes(package, version))
            yield ReleaseHistory(tuple(found), older)

    def download_site(self, package: Package) -> str | None:
        """Where WinGet downloads ``package``'s installer from, or None when unknown."""
        if self.dependency_reader is None:
            return None
        entry = self.dependency_reader.read(package.id, package.available_version, package.source)
        return entry.download_site if entry is not None else None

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
            facts = self._facts.read(self.catalog, action, packages)
        except CatalogError as err:
            logger.info("Elevation facts unavailable for the %s list: %s", action, err)
            return {}
        return {
            package_id: Privilege.of(self.router.classify(action, found))
            for package_id, found in facts.items()
        }

    def propose(
        self,
        requests: Sequence[Request],
        overrides: Mapping[str, Route] | None = None,
        *,
        unpins: Sequence[Pin] = (),
        pins: Sequence[PinRequest] = (),
    ) -> Proposal:
        """Read elevation facts and build the plan for ``requests`` and the pin changes.

        Missing facts never block a plan: those items route as unknown. Unpins
        run before the plan and pins after it (ADR-0016).

        Raises:
            PlanError: If the requests and pin changes cannot form a valid run.
        """
        QueueCheck.check(requests, unpins, pins)
        if (unpins or pins) and self.pin_store is None:
            msg = "Pins are not available here"
            raise PlanError(msg)
        with ThreadPoolExecutor(max_workers=1) as pool:
            # Nothing else needs the settings, so they are read beside the rest.
            risks = pool.submit(self._risks)
            return replace(
                self._proposal(requests, overrides, unpins=unpins, pins=pins), risks=risks.result()
            )

    def prepare(
        self,
        requests: Sequence[Request],
        *,
        unpins: Sequence[Pin] = (),
        pins: Sequence[PinRequest] = (),
    ) -> None:
        """Read ahead what :meth:`propose` needs for these changes, and keep it (ADR-0044).

        It only reads. The plan it builds on the way is dropped: Review always
        shows one built when the user asks, so a wrong guess costs only the reads.
        """
        try:
            self.propose(requests, unpins=unpins, pins=pins)
        except AppError as err:
            logger.info("Nothing prepared for Review: %s", err)

    def stop_reads(self) -> None:
        """Start no more reads for plans: the app is closing."""
        self._reads.stop()

    def _forget_reads(self) -> None:
        """Forget what was read for plans: what is installed may have changed."""
        self._reads.clear()
        self._facts.clear()

    def _proposal(
        self,
        requests: Sequence[Request],
        overrides: Mapping[str, Route] | None,
        *,
        unpins: Sequence[Pin],
        pins: Sequence[PinRequest],
    ) -> Proposal:
        """The plan for checked changes and what to know about it, without the risky settings."""
        facts: dict[str, InstallerFacts] = {}
        warnings: list[str] = []
        resolution = self._dependencies(requests)
        if resolution is not None:
            warnings.extend(resolution.warnings)
        every = [*requests, *(resolution.extra if resolution is not None else ())]
        for action in Action:
            packages = [r.package for r in every if r.action is action]
            if not packages:
                continue
            try:
                facts.update(self._facts.read(self.catalog, action, packages))
            except CatalogError as err:
                logger.warning("Elevation facts unavailable for %s: %s", action, err)
                warnings.append(f"No elevation data for {action} items ({err}).")
        chosen = dict(overrides or {})
        plan, running = self._checked(
            Planner(self.router).build(requests, facts, chosen, resolution)
        )
        warnings.extend(running)
        if plan.items and self.restart_state is not None and self.restart_state.pending():
            warnings.insert(0, RESTART_PENDING)
        state = self.broker_state()
        asks = any(i.decision.is_admin or i.decision.is_unknown for i in plan.items)
        problem = self._broker_problem(state) if asks else None
        return Proposal(
            plan,
            tuple(warnings),
            state,
            tuple(requests),
            facts,
            chosen,
            self._brokered(plan, state, problem),
            tuple(unpins),
            tuple(pins),
            problem,
            dependencies=resolution,
            several=self._several(plan),
        )

    def _several(self, plan: Plan) -> dict[str, tuple[str, ...]]:
        """The uninstalls that name no version although several are installed, by package id."""
        items = [i for i in plan.uninstall_items if i.target_version is None]
        state = self.installed_state
        if state is None or not items:
            return {}
        with ThreadPoolExecutor(max_workers=VERSION_READERS) as pool:
            found = list(pool.map(lambda i: self._versions_of(state, i), items))
        return {
            item.package.id: versions
            for item, versions in zip(items, found, strict=True)
            if versions is not None and len(versions) > 1
        }

    def _versions_of(self, state: InstalledState, item: PlanItem) -> tuple[str, ...] | None:
        """The installed versions of one package; an unreadable answer is not kept."""
        return self._reads.get(
            ("versions", item.package.id, item.scope),
            lambda: state.versions(item.package.id, item.scope),
            keep=lambda versions: versions is not None,
        )

    def choose_versions(
        self, proposal: Proposal, chosen: Mapping[str, Collection[str]]
    ) -> Proposal:
        """``proposal`` with one uninstall step per chosen version (ADR-0038).

        Raises:
            PlanError: If a package has no version chosen, or one that is not installed.
        """
        requests: list[Request] = []
        for request in proposal.requests:
            installed = proposal.several.get(request.package.id)
            if installed is None or request.action is not Action.UNINSTALL:
                requests.append(request)
                continue
            picked = chosen.get(request.package.id, ())
            if not picked or not set(picked) <= set(installed):
                msg = (
                    f"Choose which versions of {request.package.id} to uninstall: "
                    f"{', '.join(installed)}"
                )
                raise PlanError(msg)
            requests.extend(
                Request(replace(request.package, installed_version=v), request.action, v)
                for v in installed
                if v in picked
            )
        decided = replace(proposal, requests=tuple(requests), several={})
        return self.revise(decided, proposal.overrides)

    def _checked(self, plan: Plan) -> tuple[Plan, list[str]]:
        """``plan`` with what the history and the running programs say, and its warnings."""
        entries = self.history_store.entries() if self.history_store is not None else []
        return RunningCheck(self.processes).noted(UpgradeDenials.of(entries).applied(plan))

    def _dependencies(self, requests: Sequence[Request]) -> Resolution | None:
        """The dependency steps ``requests`` need, when manifests can be read."""
        if self.dependency_reader is None or all(r.action is Action.UNINSTALL for r in requests):
            return None
        if self._installed_now is None:
            try:
                self._installed_now = {p.id.casefold(): p for p in self.catalog.installed()}
            except CatalogError as err:
                logger.warning("Installed packages unavailable for dependencies: %s", err)
                return None
        reader = RecentManifests(self.dependency_reader, self._reads)
        return DependencyResolver(reader, self._installed_now).resolve(requests)

    def revise(self, proposal: Proposal, overrides: Mapping[str, Route]) -> Proposal:
        """Rebuild ``proposal`` with new route choices, reusing its facts."""
        chosen = dict(overrides)
        plan, _running = self._checked(
            Planner(self.router).build(
                proposal.requests, proposal.facts, chosen, proposal.dependencies
            )
        )
        return Proposal(
            plan,
            proposal.warnings,
            proposal.broker,
            proposal.requests,
            proposal.facts,
            chosen,
            self._brokered(plan, proposal.broker, proposal.broker_problem),
            proposal.unpins,
            proposal.pins,
            proposal.broker_problem,
            proposal.risks,
            proposal.dependencies,
            proposal.several,
        )

    def acknowledge(self, risks: Iterable[RiskySetting]) -> bool:
        """Record that the user accepted ``risks``; False when it could not be saved."""
        names = [risk.name for risk in risks]
        if self.acknowledgements is None or not names:
            return True
        try:
            self.acknowledgements.acknowledge(names)
        except OSError as err:
            logger.warning("Could not save the acknowledgement of %s: %s", ", ".join(names), err)
            return False
        return True

    def needs_notice(self) -> bool:
        """Whether the installer notice has not been accepted yet (UX-41)."""
        if self.acknowledgements is None:
            return False
        return INSTALLER_NOTICE not in self.acknowledgements.acknowledged()

    def accept_notice(self) -> bool:
        """Record that the user read the installer notice; False when it was not saved."""
        if self.acknowledgements is None:
            return True
        try:
            self.acknowledgements.acknowledge([INSTALLER_NOTICE])
        except OSError as err:
            logger.warning("Could not save the installer notice: %s", err)
            return False
        return True

    def reset_acknowledgements(self) -> bool:
        """Forget every acknowledgement, so each warning shows again; False when it failed."""
        if self.acknowledgements is None:
            return True
        try:
            self.acknowledgements.clear()
        except OSError as err:
            logger.warning("Could not reset the acknowledgements: %s", err)
            return False
        return True

    def risky_settings(self) -> tuple[RiskySetting, ...]:
        """Every risky WinGet setting that is on now, accepted or not."""
        return self._settings(self._probed)

    def _probed(self) -> tuple[RiskySetting, ...]:
        """What the probe says now."""
        return self.settings_probe.risky() if self.settings_probe is not None else ()

    @staticmethod
    def _settings(read: Callable[[], tuple[RiskySetting, ...]]) -> tuple[RiskySetting, ...]:
        """What ``read`` says, or what it learned before WinGet's settings failed to read."""
        try:
            return read()
        except SettingsUnreadableError as err:
            return err.found

    def acknowledged(self) -> frozenset[str]:
        """Names of the risky settings the user accepted."""
        if self.acknowledgements is None:
            return frozenset()
        return self.acknowledgements.acknowledged()

    def _risks(self) -> tuple[RiskySetting, ...]:
        """Risky settings that are on and not accepted yet."""
        accepted = self.acknowledged()
        found = self._settings(lambda: self._reads.get("risky settings", self._probed))
        return tuple(risk for risk in found if risk.name not in accepted)

    def _broker_problem(self, state: BrokerState) -> BrokerProblem | None:
        """Why a broker the user installed cannot run admin items, if it cannot."""
        if self.broker is None:
            return None
        return OUTDATED_BROKER if state is BrokerState.HASH_MISMATCH else None

    def _brokered(
        self, plan: Plan, state: BrokerState, problem: BrokerProblem | None
    ) -> frozenset[int]:
        """Return the admin item seqs the broker will run."""
        if self.broker is None or state is not BrokerState.READY or problem is not None:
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

    def _executor(self, broker: BrokerGateway | None) -> Executor:
        """An executor with this service's runner and checks, and ``broker`` if any."""
        return Executor(
            self.runner,
            broker,
            gate=self.installer_gate,
            processes=self.processes,
            confirmation=Confirmation(self.installed_state, catalog=self.catalog),
        )

    def run(self, plan: Plan, progress: ProgressSink, cancel: CancelToken) -> RunSummary:
        """Run ``plan`` and return its summary, keeping logs when a journal is set."""
        journal = self.journal() if self.journal is not None else None
        executor = self._executor(self.broker)
        return executor.run(plan, progress, cancel, journal)

    def run_queue(  # noqa: PLR0913 - the run's callbacks
        self,
        proposal: Proposal,
        progress: ProgressSink,
        cancel: CancelToken,
        pin_progress: PinSink | None = None,
        fallback: BrokerFallback | None = None,
        *,
        lost: BrokerLost | None = None,
        log_opened: Callable[[str], None] | None = None,
    ) -> RunSummary:
        """Run a reviewed queue in the order of ADR-0016 and return one summary.

        Unpins run first; an upgrade whose unpin failed is skipped. The plan
        runs next, exactly as :meth:`run` runs it. Pins run last; a pin whose
        install did not succeed is skipped. Cancelling skips every step that
        has not started.

        The broker starts before the first step. A broker the proposal already
        calls unusable is not started, so it costs no UAC prompt; when it fails
        to start, ``fallback`` decides whether to run without it. When it stops
        during the run, ``lost`` decides what follows (ADR-0021).
        ``log_opened`` gets the run log's path once the file exists; a run of
        pin changes alone keeps none.

        Raises:
            RunDeclinedError: If ``fallback`` says not to run; nothing has run then.
        """
        problem = proposal.broker_problem
        broker = self.broker if problem is None else None
        executor = self._executor(broker)
        opened = executor.open_broker(proposal.plan, fallback)
        if problem is not None and proposal.plan.admin_items:
            opened = OpenedBroker(warning=BROKER_NOT_USED.format(reason=problem.reason))
        timer = StepTimer(progress, pin_progress or (lambda _result: None))
        try:
            summary = self._run_steps(
                proposal,
                timer.progress,
                cancel,
                report=timer.report,
                executor=executor,
                opened=opened,
                lost=lost,
                log_opened=log_opened,
            )
            if (note := PathNotes.of(summary)) is not None:
                summary.warnings.append(note)
            self._record(summary, timer)
            return summary
        finally:
            if opened.session is not None:
                opened.session.close()

    def _run_steps(  # noqa: PLR0913 - the parts of one run
        self,
        proposal: Proposal,
        progress: ProgressSink,
        cancel: CancelToken,
        *,
        report: PinSink,
        executor: Executor,
        opened: OpenedBroker,
        lost: BrokerLost | None,
        log_opened: Callable[[str], None] | None,
    ) -> RunSummary:
        """Run the unpins, the plan, and the pins; the broker, if any, is open."""
        unpinned = [self._unpin_step(pin, proposal, cancel, report) for pin in proposal.unpins]
        failed = {r.package.id.casefold() for r in unpinned if r.status is not ItemStatus.SUCCEEDED}
        plan = proposal.plan
        held = [
            i
            for i in plan.items
            if i.action is Action.UPGRADE and i.package.id.casefold() in failed
        ]
        for item in held:
            progress(Progress(item.seq, ItemStatus.SKIPPED, UNPIN_FAILED))
        runnable = Plan(tuple(i for i in plan.items if i not in held))
        if runnable.items:
            journal = self.journal() if self.journal is not None else None
            summary = executor.run(
                runnable, progress, cancel, journal, opened, lost=lost, log_opened=log_opened
            )
        else:
            summary = RunSummary(runnable)
        summary.plan = plan
        for item in held:
            summary.record(ItemResult(item.seq, ItemStatus.SKIPPED, message=UNPIN_FAILED))
        installed = {
            i.package.id.casefold()
            for i in plan.items
            if i.action is Action.INSTALL
            and (result := summary.results.get(i.seq)) is not None
            and result.status is ItemStatus.SUCCEEDED
        }
        installing = {i.package.id.casefold() for i in plan.items if i.action is Action.INSTALL}
        pinned = [
            self._pin_step(request, cancel, report, installing - installed)
            for request in proposal.pins
        ]
        summary.cancelled = summary.cancelled or (
            cancel.is_cancelled and any(r.message == CANCELLED for r in [*unpinned, *pinned])
        )
        summary.pin_results = [*unpinned, *pinned]
        # Installed versions changed; the next plan starts from fresh reads.
        self._forget_reads()
        self._installed_now = None
        return summary

    def history(self) -> list[HistoryEntry]:
        """Every step Wingbay ran, newest first; empty without a history store."""
        if self.history_store is None:
            return []
        return list(reversed(self.history_store.entries()))

    def _record(self, summary: RunSummary, timer: StepTimer) -> None:
        """Add the run's steps to the history; a failure only adds a warning."""
        if self.history_store is None:
            return
        now = self.clock().isoformat(timespec="seconds")
        pins = [self._pin_entry(result, now, summary, timer) for result in summary.pin_results]
        entries = [entry for entry in pins if entry.action == Step.UNPIN.value]
        for item in summary.plan.items:
            result = summary.results.get(item.seq)
            if result is None:
                continue
            entries.append(
                HistoryEntry(
                    time=now,
                    action=item.action.value,
                    package_id=item.package.id,
                    name=item.package.name,
                    from_version=item.package.installed_version,
                    to_version=None if item.action is Action.UNINSTALL else item.target_version,
                    route="broker" if item.seq in summary.brokered else item.route.value,
                    status=result.status.name.lower(),
                    exit_code=result.exit_code,
                    message=result.message,
                    seconds=timer.items.get(item.seq),
                    log=summary.item_logs.get(item.seq),
                    run_log=summary.log_path,
                    seq=item.seq,
                )
            )
        entries.extend(entry for entry in pins if entry.action != Step.UNPIN.value)
        try:
            self.history_store.append(entries)
        except OSError as err:
            logger.warning("Cannot write the history: %s", err)
            summary.warnings.append(f"The history was not saved: {err}")

    @staticmethod
    def _pin_entry(
        result: PinStepResult, now: str, summary: RunSummary, timer: StepTimer
    ) -> HistoryEntry:
        """The history entry for one pin change."""
        return HistoryEntry(
            time=now,
            action=result.step.value,
            package_id=result.package.id,
            name=result.package.name,
            from_version=None,
            to_version=None,
            route="pins",
            status=result.status.name.lower(),
            message="; ".join(part for part in (result.detail, result.message) if part),
            seconds=timer.pins.get(result.package.id),
            run_log=summary.log_path,
        )

    def _unpin_step(
        self, pin: Pin, proposal: Proposal, cancel: CancelToken, report: PinSink
    ) -> PinStepResult:
        """Remove one pin, or skip it after a cancel."""
        package = next(
            (r.package for r in proposal.requests if r.package.id == pin.package_id),
            Package(pin.package_id, pin.package_id, source=pin.source, pinned=True),
        )
        start = PinStepResult(
            Step.UNPIN,
            package,
            ItemStatus.RUNNING,
            detail=f"{pin.kind.label} {pin.version}".strip(),
            command=CommandLine.join(PinCommand.remove(pin.package_id, pin.source)),
        )
        if cancel.is_cancelled:
            return self._reported(report, start, ItemStatus.SKIPPED, CANCELLED)
        report(start)
        try:
            outcome = self._pins().remove(pin)
        except PinError as err:
            outcome = PinOutcome(pin.package_id, ok=False, message=str(err))
        return self._finished(report, start, outcome)

    def _pin_step(
        self, request: PinRequest, cancel: CancelToken, report: PinSink, failed: set[str]
    ) -> PinStepResult:
        """Add one pin, or skip it after a cancel or a failed install."""
        package = request.package
        command = PinCommand.add(package, request.kind, request.version)
        start = PinStepResult(
            Step.PIN,
            package,
            ItemStatus.RUNNING,
            detail=request.detail,
            command=CommandLine.join(command),
        )
        if cancel.is_cancelled or package.id.casefold() in failed:
            reason = CANCELLED if cancel.is_cancelled else INSTALL_FAILED
            return self._reported(report, start, ItemStatus.SKIPPED, reason)
        report(start)
        try:
            outcome = self._pins().add(package, request.kind, request.version)
        except PinError as err:
            outcome = PinOutcome(package.id, ok=False, message=str(err))
        return self._finished(report, start, outcome)

    @classmethod
    def _finished(cls, report: PinSink, start: PinStepResult, outcome: PinOutcome) -> PinStepResult:
        if outcome.ok:
            return cls._reported(report, start, ItemStatus.SUCCEEDED, "")
        message = DisplayText.clean(outcome.message, limit=300)
        return cls._reported(report, start, ItemStatus.FAILED, message)

    @staticmethod
    def _reported(
        report: PinSink, start: PinStepResult, status: ItemStatus, message: str
    ) -> PinStepResult:
        result = replace(start, status=status, message=message)
        report(result)
        return result


class PackageOrder:
    """Stable display order for package lists."""

    @staticmethod
    def key(package: Package) -> tuple[str, str]:
        """Sort by name, then id, ignoring case."""
        return (package.name.casefold(), package.id.casefold())


class StepTimer:
    """Pass progress on, and time each step from its first running event to its result."""

    def __init__(self, progress: ProgressSink, report: PinSink) -> None:
        self._progress = progress
        self._report = report
        self._started: dict[tuple[str, object], float] = {}
        self.items: dict[int, float] = {}
        self.pins: dict[str, float] = {}

    def progress(self, event: Progress) -> None:
        """Time a plan item, then pass the event on."""
        if (seconds := self._time(("item", event.seq), event.status)) is not None:
            self.items[event.seq] = seconds
        self._progress(event)

    def report(self, result: PinStepResult) -> None:
        """Time a pin change, then pass the result on."""
        key = result.package.id
        if (seconds := self._time(("pin", key), result.status)) is not None:
            self.pins[key] = seconds
        self._report(result)

    def _time(self, key: tuple[str, object], status: ItemStatus) -> float | None:
        """Note when ``key`` starts; return its seconds once it ends."""
        now = time.monotonic()
        if status is ItemStatus.RUNNING:
            self._started.setdefault(key, now)
        elif status.is_final and key in self._started:
            return round(now - self._started.pop(key), 1)
        return None
