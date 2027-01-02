"""View state for the package grid, kept free of Textual so it is easy to test.

One grid lists installed packages, their updates, pins, and search results.
A Type filter and a text filter narrow it; each row's state decides which
actions apply to it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Final

from wingbay import labels
from wingbay.packages import Action, Package, PackageDetails, ReleaseHistory
from wingbay.pins import Pin, PinKind
from wingbay.planning import (
    ActionQueue,
    PinRequest,
    Privilege,
    QueueRules,
    Request,
    Selection,
    Step,
)
from wingbay.shared import DisplayText

MARK_SELECTED: Final = "■"
MARK_NONE: Final = " "
PRIVILEGE_PENDING: Final = "…"
# Shown in the Source column for packages no configured source provides.
LOCAL_SOURCE: Final = "Local"
# Names listed per reason in a skip note before the rest are counted.
NOTE_NAMES: Final = 3

# Why p skips a pinned row among unpinned ones.
ALREADY_PINNED: Final = "already pinned; p on pinned rows alone unpins"
# Why a pinned row is skipped when the user keeps its pin in the confirmation.
KEPT_PINNED: Final = "pinned"

# Selected packages to read ahead for at most; each costs a WinGet call.
READ_AHEAD: Final = 25
# WinGet's own source, which has no agreements to accept.
COMMUNITY_SOURCE: Final = "winget"

# Shown in the Available column while a search row's version loads.
VERSION_PENDING: Final = "…"


class Load(StrEnum):
    """Where a list is in loading: never asked, on its way, shown, or failed."""

    IDLE = "idle"
    LOADING = "loading"
    LOADED = "loaded"
    FAILED = "failed"


class RowState(StrEnum):
    """The State column: what a row is, which decides the actions that apply."""

    UPGRADE = "Upgrade Available"
    INSTALLED = "Installed"
    PINNED = "Pinned"
    UNKNOWN_VERSION = "Unknown Version"
    AVAILABLE = "Available"
    # WinGet keeps a pin for a package that is not installed: a stale pin.
    STALE_PIN = "Pin Only"

    @classmethod
    def of(cls, package: Package) -> RowState:
        """The state of ``package``; a pin or an unknown version wins over an update."""
        if package.pinned:
            return cls.PINNED if package.is_installed else cls.STALE_PIN
        if not package.is_installed:
            return cls.AVAILABLE
        if package.has_unknown_version:
            return cls.UNKNOWN_VERSION
        if package.is_upgradable:
            return cls.UPGRADE
        return cls.INSTALLED


class TypeFilter(StrEnum):
    """The Type filter, in the order the grid offers it."""

    INSTALLED = "installed"
    UPGRADES = "upgrades"
    PINNED = "pinned"
    # Packages the sources offer that are not installed.
    AVAILABLE = "available"
    ALL = "all"

    @property
    def label(self) -> str:
        """The filter's name, as the filter bar shows it."""
        return self.value.capitalize()

    @property
    def key(self) -> str:
        """The number key that picks this filter."""
        return str(list(TypeFilter).index(self) + 1)

    @property
    def searches(self) -> bool:
        """True for Available and All, which list search results and so need filter text."""
        return self in {TypeFilter.AVAILABLE, TypeFilter.ALL}

    def includes(self, package: Package) -> bool:
        """Whether a row for ``package`` belongs under this filter."""
        if self is TypeFilter.UPGRADES:
            return package.is_upgradable
        if self is TypeFilter.INSTALLED:
            return package.is_installed
        if self is TypeFilter.PINNED:
            return package.pinned
        if self is TypeFilter.AVAILABLE:
            return not package.is_installed and not package.pinned
        return True


class Hints:
    """Short explanations for rows that bulk selection skips."""

    UNKNOWN_VERSION: Final = "Unknown installed version: a skips it; A and x select it."
    PIN: Final = {
        PinKind.PINNING: "Pinned (Pinning): a skips it; u asks before upgrading it; p unpins it.",
        PinKind.BLOCKING: "Pinned (Blocking): a skips it; p unpins it to upgrade; P changes it.",
        PinKind.GATING: "Pinned (Gating {range}): a skips it; p unpins it to go past the range.",
    }
    STALE_PIN: Final = "Pinned but not installed: only an unpin (p) applies."

    @classmethod
    def of(cls, package: Package, pin: Pin | None) -> str | None:
        """The hint for ``package``, or None when it needs none."""
        state = RowState.of(package)
        if state is RowState.UNKNOWN_VERSION:
            return cls.UNKNOWN_VERSION
        if state is RowState.STALE_PIN:
            return cls.STALE_PIN
        if state is not RowState.PINNED:
            return None
        if pin is None:
            return cls.PIN[PinKind.PINNING]
        return cls.PIN[pin.kind].format(range=DisplayText.cell(pin.version, limit=40))


@dataclass(frozen=True, slots=True)
class Skip:
    """A selected package an action leaves out, and why."""

    package: Package
    reason: str


@dataclass(slots=True)
class Split:
    """The packages an action applies to, and the ones it skips."""

    chosen: list[Package] = field(default_factory=list[Package])
    skipped: list[Skip] = field(default_factory=list[Skip])

    def note(self, verb: str) -> str:
        """A sentence naming what is skipped and why; empty when nothing is.

        ``Skips 2 of 5 selected: Contoso Atlas, Fabrikam Beacon (up to date).`` or,
        when nothing is left, ``Nothing to upgrade: Litware Orbit (not installed).``
        """
        if not self.skipped:
            return ""
        groups: dict[str, list[str]] = {}
        for skip in self.skipped:
            groups.setdefault(skip.reason, []).append(DisplayText.cell(skip.package.name, limit=40))
        detail = "; ".join(f"{self._names(names)} ({reason})" for reason, names in groups.items())
        if not self.chosen:
            return f"Nothing to {verb}: {detail}."
        total = len(self.chosen) + len(self.skipped)
        return f"Skips {len(self.skipped)} of {total} selected: {detail}."

    @staticmethod
    def _names(names: list[str]) -> str:
        shown = ", ".join(names[:NOTE_NAMES])
        rest = len(names) - NOTE_NAMES
        return f"{shown} and {rest} more" if rest > 0 else shown


class Rules:
    """Which action a row's Admin column and C describe, from its state."""

    @staticmethod
    def primary(package: Package) -> Action | None:
        """The row's main action: upgrade with an update, install when available."""
        if package.is_upgradable:
            return Action.UPGRADE
        if package.is_installed:
            return Action.UNINSTALL
        if package.pinned or package.source is None:
            return None
        return Action.INSTALL


@dataclass(slots=True)
class Queued:
    """What one key press did to the queue: rows it queued, replaced steps on, and skipped."""

    step: Step
    added: list[Package] = field(default_factory=list[Package])
    # Queued rows that had an earlier, contradicting step, which this one replaced.
    replaced: list[Package] = field(default_factory=list[Package])
    # Rows the step was dequeued from, because every target had it, and how many
    # of them lost another step that needed it.
    removed: list[Package] = field(default_factory=list[Package])
    followed: int = 0
    split: Split = field(default_factory=Split)

    @property
    def speaks_for_itself(self) -> bool:
        """True when one row gained or lost the step and nothing else happened.

        The Queue column and the queued count already show that, so it needs no message.
        """
        if self.replaced or self.followed or self.split.skipped:
            return False
        return len(self.added) + len(self.removed) == 1

    def message(self) -> str:
        """A sentence for the message line: what changed, then what was skipped."""
        parts: list[str] = []
        name = self.step.label
        if self.added:
            parts.append(f"Queued {name} for {labels.counted(len(self.added), 'package').lower()}.")
        if self.removed:
            count = labels.counted(len(self.removed), "package").lower()
            parts.append(f"Dequeued {name} for {count}.")
        if self.followed:
            count = labels.counted(self.followed, "package").lower()
            parts.append(f"This also dequeued a step that needed it for {count}.")
        if self.replaced:
            count = labels.counted(len(self.replaced), "package").lower()
            parts.append(f"This replaced an earlier step for {count}.")
        note = self.split.note(self.step.value)
        return " ".join([*parts, note] if note else parts)


@dataclass(slots=True)
class SearchState:
    """One Type filter's search of the sources: its results, text, state, and error."""

    # Results that are not installed, plus kept results of earlier searches.
    found: list[Package] = field(default_factory=list[Package])
    search_query: str = ""
    search: Load = Load.IDLE
    search_error: str = ""
    # Ids the latest finished search returned, case-folded, and its text.
    latest: set[str] = field(default_factory=set[str])
    latest_query: str = ""
    # How many packages the latest search returned, installed ones included.
    matched: int = 0
    # Why the slower network sources could not be searched, if they could not.
    remote_error: str = ""


@dataclass(slots=True)
class GridState:
    """Rows, filters, selection, and loading state for the package grid.

    Each Type filter keeps its own filter text, and Available and All each keep
    their own search, so nothing typed or found on one shows on another. The
    queue and the selection are shared.
    """

    installed: list[Package] = field(default_factory=list[Package])
    pins: list[Pin] = field(default_factory=list[Pin])
    type: TypeFilter = TypeFilter.INSTALLED
    # The filter text of each Type filter.
    queries: dict[TypeFilter, str] = field(default_factory=lambda: dict.fromkeys(TypeFilter, ""))
    # The searches of the Type filters that search the sources.
    searches: dict[TypeFilter, SearchState] = field(
        default_factory=lambda: {kind: SearchState() for kind in TypeFilter if kind.searches}
    )
    selection: Selection = field(default_factory=Selection)
    load: Load = Load.IDLE
    error: str = ""
    pins_load: Load = Load.LOADING
    pin_error: str | None = None
    # Whether each action needs admin rights, read in the background.
    privileges: dict[tuple[Action, str], Privilege] = field(
        default_factory=dict[tuple[Action, str], Privilege]
    )
    # Changes queued across packages, run together from Review.
    queue: ActionQueue = field(default_factory=ActionQueue)
    # Rows dequeued under Available or All, which stay listed until the user moves on.
    dequeued: set[str] = field(default_factory=set[str])
    # Search rows whose Available version is still loading.
    versions_pending: set[str] = field(default_factory=set[str])
    # What each package is, by id, or the note shown when it cannot be read.
    details: dict[str, PackageDetails | str] = field(
        default_factory=dict[str, PackageDetails | str]
    )
    # Release notes read in full, by id, installed version, and target version.
    releases: dict[tuple[str, str | None, str | None], ReleaseHistory] = field(
        default_factory=dict[tuple[str, str | None, str | None], ReleaseHistory]
    )
    # Where each package's installer comes from, by id; None when it cannot be read.
    downloads: dict[str, str | None] = field(default_factory=dict[str, str | None])

    # Loading

    def start_loading(self) -> None:
        """Mark the installed list as on its way."""
        self.load = Load.LOADING
        self.error = ""

    def failed(self, message: str) -> None:
        """Mark the installed list as failed with ``message``; its old rows stay."""
        self.load = Load.FAILED
        self.error = message

    def replace_installed(self, packages: list[Package]) -> None:
        """Swap in a fresh installed list and drop selections that no longer exist."""
        self.installed = packages
        self.load = Load.LOADED
        self.error = ""
        self._retain()

    def replace_pins(self, pins: list[Pin], error: str | None) -> None:
        """Swap in the pins, or record why they cannot be read."""
        self.pins = pins
        self.pin_error = error
        self.pins_load = Load.LOADED if error is None else Load.FAILED
        self._retain()

    # The current Type filter's text and search

    @property
    def query(self) -> str:
        """The current Type filter's text."""
        return self.queries[self.type]

    @query.setter
    def query(self, value: str) -> None:
        self.queries[self.type] = value

    def search_of(self, kind: TypeFilter | None = None) -> SearchState:
        """The search of ``kind`` (default: the current filter); idle for local filters."""
        return self.searches.get(kind or self.type) or SearchState()

    @property
    def found(self) -> list[Package]:
        """The current filter's search results, plus rows any search keeps."""
        return self._found(self.type)

    @property
    def search(self) -> Load:
        """Where the current filter's search is."""
        return self.search_of().search

    @property
    def search_query(self) -> str:
        """The text of the current filter's search."""
        return self.search_of().search_query

    @property
    def search_error(self) -> str:
        """Why the current filter's search failed."""
        return self.search_of().search_error

    @property
    def latest_query(self) -> str:
        """The text of the current filter's latest finished search."""
        return self.search_of().latest_query

    def _wanted(self, kind: TypeFilter, query: str) -> SearchState | None:
        """``kind``'s search, when its filter text is still ``query``; else None."""
        search = self.searches.get(kind)
        if search is None or query.strip() != self.queries[kind].strip():
            return None
        return search

    def start_search(self, query: str, kind: TypeFilter | None = None) -> None:
        """Mark a search for ``query`` as on its way."""
        search = self.searches.get(kind or self.type)
        if search is None:
            return
        search.search_query = query.strip()
        search.search = Load.LOADING
        search.search_error = ""
        search.remote_error = ""

    def replace_found(
        self, query: str, packages: Iterable[Package], kind: TypeFilter | None = None
    ) -> bool:
        """Show the results of ``kind``'s search for ``query``; False when no longer wanted.

        Kept rows from earlier searches stay, so a selection survives a new search.
        """
        search = self._wanted(kind or self.type, query)
        if search is None:
            return False
        every = list(packages)
        installed = self._installed_ids()
        fresh = [p for p in every if p.id.casefold() not in installed]
        latest = {p.id.casefold() for p in fresh}
        kept = [p for p in search.found if self._kept(p) and p.id.casefold() not in latest]
        search.found = fresh + kept
        search.latest = latest
        search.latest_query = query.strip()
        search.search_query = query.strip()
        search.search = Load.LOADED
        search.search_error = ""
        search.matched = len(every)
        return True

    def add_found(
        self, query: str, packages: Iterable[Package], kind: TypeFilter | None = None
    ) -> list[Package]:
        """Append more results of ``kind``'s search (a slower source); return the new rows.

        Nothing is added when that filter has moved on from ``query``.
        """
        search = self._wanted(kind or self.type, query)
        if search is None or query.strip() != search.latest_query:
            return []
        every = list(packages)
        known = self._installed_ids() | {p.id.casefold() for p in search.found}
        fresh = [p for p in every if p.id.casefold() not in known]
        search.found = [*search.found, *fresh]
        search.latest |= {p.id.casefold() for p in fresh}
        search.matched += len(every)
        return fresh

    def remote_failed(self, query: str, message: str, kind: TypeFilter | None = None) -> bool:
        """Record why the network sources could not be searched for ``query``."""
        search = self._wanted(kind or self.type, query)
        if search is None:
            return False
        search.remote_error = message
        return True

    def fill_versions(
        self, query: str, versions: dict[str, str], kind: TypeFilter | None = None
    ) -> list[Package]:
        """Fill the Available version of ``kind``'s search rows; return the rows that changed.

        Late versions for a search the filter has moved on from are dropped.
        """
        search = self.searches.get(kind or self.type)
        if search is None or query.strip() != search.latest_query:
            return []
        changed: list[Package] = []
        filled: list[Package] = []
        for package in search.found:
            version = versions.get(package.id)
            self.versions_pending.discard(package.id)
            if version is not None and package.available_version is None:
                fresh = replace(package, available_version=version)
                changed.append(fresh)
                filled.append(fresh)
            else:
                filled.append(package)
        search.found = filled
        return changed

    def search_failed(self, query: str, message: str, kind: TypeFilter | None = None) -> bool:
        """Record a failed search for ``query``; False when it is no longer wanted."""
        search = self._wanted(kind or self.type, query)
        if search is None:
            return False
        search.search = Load.FAILED
        search.search_error = message
        return True

    def clear_search(self, kind: TypeFilter | None = None) -> None:
        """Forget ``kind``'s search, keeping only the rows it keeps."""
        search = self.searches.get(kind or self.type)
        if search is None:
            return
        search.found = [p for p in search.found if self._kept(p)]
        search.latest = set()
        search.latest_query = ""
        search.search_query = ""
        search.search = Load.IDLE
        search.search_error = ""
        search.remote_error = ""
        search.matched = 0

    # Rows

    def rows(self, kind: TypeFilter | None = None) -> list[Package]:
        """Every row ``kind`` (default: the current filter) can show.

        Installed packages, pins without one, then ``kind``'s search results and
        the rows any search keeps (selected, queued, or just dequeued).
        """
        installed = self._installed_ids()
        orphans = [
            Package(pin.package_id, pin.package_id, source=pin.source, pinned=True)
            for pin in self.pins
            if pin.package_id.casefold() not in installed
        ]
        known = installed | {p.id.casefold() for p in orphans}
        found = [p for p in self._found(kind or self.type) if p.id.casefold() not in known]
        return [*self.installed, *orphans, *found]

    def every_row(self) -> list[Package]:
        """Rows of every filter: installed, pins without one, and every search's results."""
        seen: set[str] = set()
        rows: list[Package] = []
        for kind in TypeFilter:
            for package in self.rows(kind):
                if package.id not in seen:
                    seen.add(package.id)
                    rows.append(package)
        return rows

    def _found(self, kind: TypeFilter) -> list[Package]:
        """``kind``'s search results, then the rows other searches keep."""
        own = self.searches[kind].found if kind in self.searches else []
        ids = {p.id for p in own}
        rows = list(own)
        for other, search in self.searches.items():
            if other is kind:
                continue
            for package in search.found:
                if package.id not in ids and self._kept(package):
                    ids.add(package.id)
                    rows.append(package)
        return rows

    def visible(self) -> list[Package]:
        """Rows the Type filter and the text filter show, in row order."""
        return [p for p in self.rows() if self._shows(self.type, p)]

    def counts(self) -> dict[TypeFilter, int]:
        """How many rows each Type filter shows with its own filter text."""
        return {
            kind: sum(1 for p in self.rows(kind) if self._shows(kind, p)) for kind in TypeFilter
        }

    @property
    def needs_text(self) -> bool:
        """True when the Type filter lists search results and there is no filter text."""
        return self.type.searches and not self.query.strip()

    def _shows(self, kind: TypeFilter, package: Package) -> bool:
        """Whether ``kind`` lists ``package``.

        Available and All list what matches their filter text, so nothing without text,
        plus every queued row they include, so the queue is always in view there.
        A row just dequeued stays until the user moves on, so it can be queued again.
        """
        if not kind.includes(package):
            return False
        if not kind.searches:
            return self._matches(kind, package)
        kept = package.id in self.queue or package.id in self.dequeued
        return kept or (bool(self.queries[kind].strip()) and self._matches(kind, package))

    def _matches(self, kind: TypeFilter, package: Package) -> bool:
        """Whether ``package`` matches ``kind``'s filter text.

        Results of the search for that text always match: WinGet also matches
        monikers and tags, which the grid cannot see.
        """
        needle = self.queries[kind].strip().casefold()
        if not needle:
            return True
        search = self.searches.get(kind)
        if (
            search is not None
            and needle == search.latest_query.casefold()
            and package.id.casefold() in search.latest
        ):
            return True
        return needle in package.name.casefold() or needle in package.id.casefold()

    def _installed_ids(self) -> set[str]:
        return {p.id.casefold() for p in self.installed}

    def _retain(self) -> None:
        self.selection.retain(p.id for p in self.every_row())

    def _kept(self, package: Package) -> bool:
        """Whether a search row outlives its search: it is selected, queued, or just dequeued."""
        return (
            package.id in self.selection or package.id in self.queue or package.id in self.dequeued
        )

    # Cells

    def mark(self, package: Package) -> str:
        """The selection column text for ``package``."""
        return MARK_SELECTED if package.id in self.selection else MARK_NONE

    def privilege(self, package: Package) -> str:
        """The Admin column: whether the row's main action needs admin rights.

        A stale pin has no package to act on, so its Admin cell is blank.
        """
        if RowState.of(package) is RowState.STALE_PIN:
            return ""
        action = Rules.primary(package)
        if action is None:
            return str(Privilege.UNKNOWN)
        found = self.privileges.get((action, package.id))
        return PRIVILEGE_PENDING if found is None else str(found)

    def missing_privileges(self, packages: Sequence[Package]) -> list[tuple[Action, list[Package]]]:
        """``packages`` whose Admin column has not loaded, grouped by main action."""
        groups: dict[Action, list[Package]] = {}
        for package in packages:
            action = Rules.primary(package)
            if action is not None and (action, package.id) not in self.privileges:
                groups.setdefault(action, []).append(package)
        return list(groups.items())

    def available(self, package: Package) -> str:
        """The Available column: the version, or a placeholder while it loads."""
        if package.available_version is None and package.id in self.versions_pending:
            return VERSION_PENDING
        return DisplayText.cell(package.available_version)

    def queued(self, package: Package) -> str:
        """The Queue column: queued steps in run order, such as ``Unpin, Upgrade``."""
        return ", ".join(step.label for step in self.queue.steps(package.id))

    def pin_of(self, package: Package) -> Pin | None:
        """The pin WinGet keeps for ``package``, if any."""
        wanted = package.id.casefold()
        return next((p for p in self.pins if p.package_id.casefold() == wanted), None)

    # Selection and actions

    def selected(self) -> list[Package]:
        """Selected rows, in row order."""
        return self.selection.ordered(self.every_row())

    def targets(self, highlighted: Package | None) -> list[Package]:
        """Selected rows, or the highlighted one when none are selected."""
        chosen = self.selected()
        if chosen:
            return chosen
        return [highlighted] if highlighted is not None else []

    def likely_requests(self) -> list[Request]:
        """What Review may be asked for next: the queue, then the likely action on selected rows.

        A selected row likely gets its update or its install. Uninstalls are
        never guessed, so selecting many installed packages reads nothing, and
        neither is a package of another source, whose agreements a read accepts.
        """
        guesses = [
            Request(package, action)
            for package in self.selected()
            if package.id not in self.queue
            and package.source == COMMUNITY_SOURCE
            and (action := Rules.primary(package)) in {Action.UPGRADE, Action.INSTALL}
        ]
        return [*self.queue.requests(), *guesses[:READ_AHEAD]]

    def queue_step(
        self, step: Step, packages: Sequence[Package], request: PinRequest | None = None
    ) -> Queued:
        """Queue ``step`` for each package, or dequeue it when every one has it.

        Queueing replaces the steps it contradicts, and a package that already
        has the step keeps it. Rows the step does not fit are skipped with the
        reason. A pin step needs ``request`` for the kind; each package gets its
        own copy.
        """
        queued = Queued(step)
        if self.all_have(step, packages):
            for package in packages:
                gone = self.queue.remove(package.id, step, self.pin_of(package))
                queued.followed += len(gone) > 1
                queued.removed.append(package)
                queued.split.chosen.append(package)
            self._remember(packages)
            return queued
        return self.add_step(step, packages, request)

    def add_step(
        self, step: Step, packages: Sequence[Package], request: PinRequest | None = None
    ) -> Queued:
        """Queue ``step`` for each package as :meth:`queue_step` does, but never dequeue it."""
        queued = Queued(step)
        for package in packages:
            before = self.queue.steps(package.id)
            mine = None if request is None else replace(request, package=package)
            reason = self.queue.add(step, package, self.pin_of(package), mine)
            if reason is not None:
                queued.split.skipped.append(Skip(package, reason))
                continue
            queued.added.append(package)
            queued.split.chosen.append(package)
            if set(before) - set(self.queue.steps(package.id)):
                queued.replaced.append(package)
        return queued

    def unconfirmed(self, step: Step, packages: Sequence[Package]) -> list[Package]:
        """The pinned packages to confirm before ``step`` is queued for ``packages``.

        Packages the step does not fit are left out, and so is one that already
        has the step: it was confirmed then.
        """
        return [
            package
            for package in self.eligible(step, packages).chosen
            if step not in self.queue.steps(package.id)
            and QueueRules.overrides_pin(step, package, self.queue.entry(package.id))
        ]

    def skip_pinned(
        self, step: Step, packages: Sequence[Package], pinned: Sequence[Package]
    ) -> Queued:
        """Queue ``step`` for ``packages`` except ``pinned``, which the note names."""
        left_out = {package.id for package in pinned}
        queued = self.add_step(step, [p for p in packages if p.id not in left_out])
        queued.split.skipped.extend(Skip(package, KEPT_PINNED) for package in pinned)
        return queued

    def toggle_pin(self, packages: Sequence[Package]) -> Queued:
        """Queue a Pinning pin, or an unpin when every one of ``packages`` is pinned.

        When every one already has the pin or the unpin queued, dequeue it. A row
        that already has a pin queued keeps its kind.
        """
        for step in (Step.PIN, Step.UNPIN):
            if self.all_have(step, packages):
                return self.queue_step(step, packages)
        if all(p.pinned for p in packages):
            return self.add_step(Step.UNPIN, packages)
        split = self.pin_split(packages)
        fresh = [p for p in split.chosen if Step.PIN not in self.queue.steps(p.id)]
        request = PinRequest(fresh[0], PinKind.PINNING) if fresh else None
        queued = self.add_step(Step.PIN, fresh, request)
        queued.split.skipped.extend(split.skipped)
        return queued

    def pin_split(self, packages: Sequence[Package]) -> Split:
        """What the pin keys act on: every target when all are pinned, else the unpinned ones.

        All pinned, the keys unpin them or change their pin. Otherwise the
        pinned ones are skipped, so one key never pins some rows and unpins others.
        """
        if all(p.pinned for p in packages):
            return Split(chosen=list(packages))
        split = self.eligible(Step.PIN, [p for p in packages if not p.pinned])
        split.skipped.extend(Skip(p, ALREADY_PINNED) for p in packages if p.pinned)
        return split

    def all_have(self, step: Step, packages: Sequence[Package]) -> bool:
        """True when every one of ``packages`` has ``step`` queued, so its key dequeues it."""
        return bool(packages) and all(step in self.queue.steps(p.id) for p in packages)

    def eligible(self, step: Step, packages: Sequence[Package]) -> Split:
        """Split ``packages`` by whether ``step`` fits them."""
        split = Split()
        for package in packages:
            reason = self.queue.reason(step, package, self.pin_of(package))
            if reason is None:
                split.chosen.append(package)
            else:
                split.skipped.append(Skip(package, reason))
        return split

    def dequeue(self, packages: Sequence[Package]) -> int:
        """Dequeue everything queued for ``packages``; return how many steps went."""
        count = sum(len(self.queue.remove(p.id)) for p in packages)
        self._remember(packages)
        return count

    def _remember(self, packages: Sequence[Package]) -> None:
        """Keep dequeued rows listed under Available and All until :meth:`forget_dequeued`."""
        if self.type.searches:
            self.dequeued.update(p.id for p in packages if p.id not in self.queue)

    def forget_dequeued(self) -> None:
        """Let dequeued rows leave Available and All: the user has moved on."""
        self.dequeued.clear()

    def revalidate_queue(self) -> list[tuple[Package, Step]]:
        """Check the queue against fresh rows after a refresh; return the steps dropped."""
        rows = {p.id: p for p in self.every_row()}
        return self.queue.revalidate(rows.get, self.pin_of)

    def summary(self) -> str:
        """What is selected and queued, such as ``3 Selected · 33 Queued``."""
        return labels.SELECTED_QUEUED.format(selected=len(self.selection), queued=len(self.queue))
