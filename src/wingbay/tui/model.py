"""View state for the package grid, kept free of Textual so it is easy to test.

One grid lists installed packages, their updates, pins, and search results.
A Type filter and a text filter narrow it; each row's state decides which
actions apply to it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from wingbay import labels
from wingbay.core.pins import Pin, PinKind
from wingbay.core.planner import Request
from wingbay.core.selection import Selection
from wingbay.models import Action, DisplayText, Package, Privilege

MARK_SELECTED: Final = "■"
MARK_NONE: Final = " "
PRIVILEGE_PENDING: Final = "…"
# Shown in the Source column for packages no configured source provides.
LOCAL_SOURCE: Final = "Local"
# Names listed per reason in a skip note before the rest are counted.
NOTE_NAMES: Final = 3

# Why an action leaves a selected package out.
NOT_INSTALLED: Final = "not installed"
UP_TO_DATE: Final = "up to date"
ALREADY_INSTALLED: Final = "already installed"
NO_SOURCE: Final = "no source to install from"
NOT_PINNED: Final = "not pinned"
PIN_REFUSES: Final = "{kind} pin; press P to unpin it first"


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
    NOT_INSTALLED = "Not Installed"

    @classmethod
    def of(cls, package: Package) -> RowState:
        """The state of ``package``; a pin or an unknown version wins over an update."""
        if package.pinned:
            return cls.PINNED
        if not package.is_installed:
            return cls.NOT_INSTALLED
        if package.has_unknown_version:
            return cls.UNKNOWN_VERSION
        if package.is_upgradable:
            return cls.UPGRADE
        return cls.INSTALLED


class TypeFilter(StrEnum):
    """The Type filter, in the order the grid offers it."""

    ALL = "all"
    UPGRADES = "upgrades"
    INSTALLED = "installed"
    PINNED = "pinned"
    NOT_INSTALLED = "not-installed"

    @property
    def label(self) -> str:
        """The filter's name, as its tab shows it."""
        return {
            TypeFilter.ALL: "All",
            TypeFilter.UPGRADES: "Upgrades",
            TypeFilter.INSTALLED: "Installed",
            TypeFilter.PINNED: "Pinned",
            TypeFilter.NOT_INSTALLED: "Not Installed",
        }[self]

    def includes(self, package: Package) -> bool:
        """Whether a row for ``package`` belongs under this filter."""
        match self:
            case TypeFilter.ALL:
                return True
            case TypeFilter.UPGRADES:
                return package.is_upgradable
            case TypeFilter.INSTALLED:
                return package.is_installed
            case TypeFilter.PINNED:
                return package.pinned
            case TypeFilter.NOT_INSTALLED:
                return not package.is_installed and not package.pinned


class Hints:
    """Status-line explanations for rows that bulk selection skips."""

    UNKNOWN_VERSION: Final = (
        "Unknown installed version: WinGet cannot compare versions, so A and I skip it; "
        "Space still selects it."
    )
    PIN: Final = {
        PinKind.PINNING: "Pinned (Pinning): A and I skip it, and 'upgrade all' leaves it out; "
        "u still upgrades it. P unpins it.",
        PinKind.BLOCKING: "Pinned (Blocking): A and I skip it, and WinGet will not upgrade it "
        "until you unpin it (P).",
        PinKind.GATING: "Pinned (Gating {range}): A and I skip it, and WinGet will not upgrade "
        "it past the range until you unpin it (P).",
    }

    @classmethod
    def of(cls, package: Package, pin: Pin | None) -> str | None:
        """The hint for ``package``, or None when it needs none."""
        state = RowState.of(package)
        if state is RowState.UNKNOWN_VERSION:
            return cls.UNKNOWN_VERSION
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
    """Which action applies to a row, from its state and its pin."""

    @staticmethod
    def primary(package: Package) -> Action | None:
        """The row's main action, which the Admin column and C describe."""
        if package.is_upgradable:
            return Action.UPGRADE
        if package.is_installed:
            return Action.UNINSTALL
        if package.pinned or package.source is None:
            return None
        return Action.INSTALL

    @classmethod
    def reason(cls, action: Action, package: Package, pin: Pin | None) -> str | None:
        """Why ``action`` does not apply to ``package``, or None when it does."""
        match action:
            case Action.UPGRADE:
                return cls._upgrade_reason(package, pin)
            case Action.INSTALL:
                if package.is_installed:
                    return ALREADY_INSTALLED
                if package.pinned:
                    return NOT_INSTALLED
                return NO_SOURCE if package.source is None else None
            case Action.UNINSTALL:
                return None if package.is_installed else NOT_INSTALLED

    @staticmethod
    def _upgrade_reason(package: Package, pin: Pin | None) -> str | None:
        """Blocking and Gating pins refuse an upgrade; a Pinning pin allows an explicit one."""
        if not package.is_installed:
            return NOT_INSTALLED
        if not package.is_upgradable:
            return UP_TO_DATE
        if package.pinned and pin is not None and pin.kind is not PinKind.PINNING:
            return PIN_REFUSES.format(kind=pin.kind.label)
        return None

    @classmethod
    def natural(cls, package: Package, pin: Pin | None) -> Action | Skip:
        """What Enter does to a row: upgrade it or install it, never uninstall it."""
        action = Action.UPGRADE if package.is_installed else Action.INSTALL
        reason = cls.reason(action, package, pin)
        return action if reason is None else Skip(package, reason)


@dataclass(slots=True)
class GridState:
    """Rows, filters, selection, and loading state for the package grid."""

    installed: list[Package] = field(default_factory=list[Package])
    # Search results that are not installed, plus selected results of earlier searches.
    found: list[Package] = field(default_factory=list[Package])
    pins: list[Pin] = field(default_factory=list[Pin])
    type: TypeFilter = TypeFilter.ALL
    query: str = ""
    selection: Selection = field(default_factory=Selection)
    load: Load = Load.IDLE
    error: str = ""
    # The search behind ``found``: its text, its state, and its error.
    search_query: str = ""
    search: Load = Load.IDLE
    search_error: str = ""
    pins_load: Load = Load.LOADING
    pin_error: str | None = None
    # Whether each action needs admin rights, read in the background.
    privileges: dict[tuple[Action, str], Privilege] = field(
        default_factory=dict[tuple[Action, str], Privilege]
    )
    # Ids the latest finished search returned, case-folded, and its text.
    latest: set[str] = field(default_factory=set[str])
    latest_query: str = ""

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

    def start_search(self, query: str) -> None:
        """Mark a search for ``query`` as on its way."""
        self.search_query = query.strip()
        self.search = Load.LOADING
        self.search_error = ""

    def replace_found(self, query: str, packages: Iterable[Package]) -> bool:
        """Show the results of a search for ``query``; False when it is no longer wanted.

        Selected rows from earlier searches stay, so a selection survives a new search.
        """
        if query.strip() != self.query.strip():
            return False
        installed = self._installed_ids()
        fresh = [p for p in packages if p.id.casefold() not in installed]
        latest = {p.id.casefold() for p in fresh}
        kept = [p for p in self.found if p.id in self.selection and p.id.casefold() not in latest]
        self.found = fresh + kept
        self.latest = latest
        self.latest_query = query.strip()
        self.search_query = query.strip()
        self.search = Load.LOADED
        self.search_error = ""
        return True

    def search_failed(self, query: str, message: str) -> bool:
        """Record a failed search for ``query``; False when it is no longer wanted."""
        if query.strip() != self.query.strip():
            return False
        self.search = Load.FAILED
        self.search_error = message
        return True

    def clear_search(self) -> None:
        """Forget the search, keeping only selected results."""
        self.found = [p for p in self.found if p.id in self.selection]
        self.latest = set()
        self.latest_query = ""
        self.search_query = ""
        self.search = Load.IDLE
        self.search_error = ""

    # Rows

    def rows(self) -> list[Package]:
        """Every row: installed packages, pins without one, then search results."""
        installed = self._installed_ids()
        orphans = [
            Package(pin.package_id, pin.package_id, source=pin.source, pinned=True)
            for pin in self.pins
            if pin.package_id.casefold() not in installed
        ]
        known = installed | {p.id.casefold() for p in orphans}
        found = [p for p in self.found if p.id.casefold() not in known]
        return [*self.installed, *orphans, *found]

    def visible(self) -> list[Package]:
        """Rows matching the Type filter and the text filter, in row order."""
        return [p for p in self.rows() if self.type.includes(p) and self._matches(p)]

    def counts(self) -> dict[TypeFilter, int]:
        """How many rows match the text filter under each Type filter."""
        matching = [p for p in self.rows() if self._matches(p)]
        return {kind: sum(1 for p in matching if kind.includes(p)) for kind in TypeFilter}

    def _matches(self, package: Package) -> bool:
        """Whether ``package`` matches the text filter.

        Results of the search for the current text always match: WinGet also
        matches monikers and tags, which the grid cannot see.
        """
        needle = self.query.strip().casefold()
        if not needle:
            return True
        if needle == self.latest_query.casefold() and package.id.casefold() in self.latest:
            return True
        return needle in package.name.casefold() or needle in package.id.casefold()

    def _installed_ids(self) -> set[str]:
        return {p.id.casefold() for p in self.installed}

    def _retain(self) -> None:
        self.selection.retain(p.id for p in self.rows())

    # Cells

    def mark(self, package: Package) -> str:
        """The selection column text for ``package``."""
        return MARK_SELECTED if package.id in self.selection else MARK_NONE

    def privilege(self, package: Package) -> str:
        """The Admin column: whether the row's main action needs admin rights."""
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

    def pin_of(self, package: Package) -> Pin | None:
        """The pin WinGet keeps for ``package``, if any."""
        wanted = package.id.casefold()
        return next((p for p in self.pins if p.package_id.casefold() == wanted), None)

    # Selection and actions

    def selected(self) -> list[Package]:
        """Selected rows, in row order."""
        return self.selection.ordered(self.rows())

    def targets(self, highlighted: Package | None) -> list[Package]:
        """Selected rows, or the highlighted one when none are selected."""
        chosen = self.selected()
        if chosen:
            return chosen
        return [highlighted] if highlighted is not None else []

    def split(self, action: Action, packages: Sequence[Package]) -> Split:
        """``packages`` that ``action`` applies to, and the ones it skips."""
        split = Split()
        for package in packages:
            reason = Rules.reason(action, package, self.pin_of(package))
            if reason is None:
                split.chosen.append(package)
            else:
                split.skipped.append(Skip(package, reason))
        return split

    def natural(self, packages: Sequence[Package]) -> tuple[list[Request], Split]:
        """Requests for Enter (upgrade or install each row), and what it skips."""
        requests: list[Request] = []
        split = Split()
        for package in packages:
            outcome = Rules.natural(package, self.pin_of(package))
            if isinstance(outcome, Skip):
                split.skipped.append(outcome)
            else:
                requests.append(Request(package, outcome))
                split.chosen.append(package)
        return requests, split

    def pinnable(self, packages: Sequence[Package]) -> Split:
        """``packages`` that can be pinned: installed ones, and ones pinned already."""
        split = Split()
        for package in packages:
            if package.is_installed or package.pinned:
                split.chosen.append(package)
            else:
                split.skipped.append(Skip(package, NOT_INSTALLED))
        return split

    def unpinnable(self, packages: Sequence[Package]) -> tuple[list[Pin], Split]:
        """The pins of ``packages`` to remove, and the packages that have none."""
        pins: list[Pin] = []
        split = Split()
        for package in packages:
            pin = self.pin_of(package)
            if pin is None and package.pinned:
                pin = Pin(package.id, PinKind.PINNING, package.source)
            if pin is None:
                split.skipped.append(Skip(package, NOT_PINNED))
            else:
                pins.append(pin)
                split.chosen.append(package)
        return pins, split

    def summary(self) -> str:
        """Short text such as ``3 Selected``."""
        count = len(self.selection)
        return labels.SELECTED.format(count=count) if count else labels.NOTHING_SELECTED
