"""View state for the main screen, kept free of Textual so it is easy to test."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from wingbay import labels
from wingbay.core.planner import Request
from wingbay.core.selection import Selection
from wingbay.models import Action, Package, Privilege

MARK_SELECTED: Final = "■"
MARK_NONE: Final = " "
STATUS_PINNED: Final = "pinned"
STATUS_UNKNOWN_VERSION: Final = "unknown ver"
PRIVILEGE_PENDING: Final = "…"
HINTS: Final = {
    STATUS_PINNED: "Pinned in WinGet, which hides this update: A and I skip it. Space selects "
    "it when the pin is Pinning; a Blocking or Gating pin must be removed first (P).",
    STATUS_UNKNOWN_VERSION: "Unknown installed version: WinGet cannot compare versions, "
    "so A and I skip it; Space still selects it.",
}


class Load(StrEnum):
    """Where a list is in loading: never asked, on its way, shown, or failed."""

    IDLE = "idle"
    LOADING = "loading"
    LOADED = "loaded"
    FAILED = "failed"


class Tab(StrEnum):
    """Main screen tabs; each one selects packages for one action."""

    UPDATES = "updates"
    INSTALLED = "installed"
    SEARCH = "search"

    @property
    def action(self) -> Action:
        """The action selected rows get."""
        return {
            Tab.UPDATES: Action.UPGRADE,
            Tab.INSTALLED: Action.UNINSTALL,
            Tab.SEARCH: Action.INSTALL,
        }[self]

    @property
    def label(self) -> str:
        """Tab label."""
        return {
            Tab.UPDATES: "Updates",
            Tab.INSTALLED: "Installed",
            Tab.SEARCH: "Search",
        }[self]


@dataclass(slots=True)
class TabState:
    """Rows, filter, and selection for one tab."""

    tab: Tab
    packages: list[Package] = field(default_factory=list[Package])
    query: str = ""
    selection: Selection = field(default_factory=Selection)
    load: Load = Load.IDLE
    error: str = ""

    def start_loading(self) -> None:
        """Mark the list as on its way."""
        self.load = Load.LOADING
        self.error = ""

    def failed(self, message: str) -> None:
        """Mark the list as failed with ``message``; its old rows stay."""
        self.load = Load.FAILED
        self.error = message

    def visible(self) -> list[Package]:
        """Packages matching the filter, in list order."""
        needle = self.query.strip().casefold()
        if not needle:
            return list(self.packages)
        return [
            p for p in self.packages if needle in p.name.casefold() or needle in p.id.casefold()
        ]

    def replace(self, packages: list[Package]) -> None:
        """Swap in fresh rows and drop selections that no longer exist."""
        self.packages = packages
        self.selection.retain(p.id for p in packages)
        self.load = Load.LOADED
        self.error = ""

    def mark(self, package: Package) -> str:
        """The selection column text for ``package``."""
        return MARK_SELECTED if package.id in self.selection else MARK_NONE

    @staticmethod
    def status(package: Package) -> str:
        """The Status column text: why select-all and invert skip ``package``."""
        if package.pinned:
            return STATUS_PINNED
        if not Selection.is_bulk_eligible(package):
            return STATUS_UNKNOWN_VERSION
        return ""

    def requests(self) -> list[Request]:
        """Selected packages as plan requests, in list order."""
        return [Request(p, self.tab.action) for p in self.selection.ordered(self.packages)]


@dataclass(slots=True)
class MainState:
    """All three tabs."""

    tabs: dict[Tab, TabState] = field(default_factory=lambda: {tab: TabState(tab) for tab in Tab})
    # Whether each action needs admin rights, read in the background.
    privileges: dict[tuple[Action, str], Privilege] = field(
        default_factory=dict[tuple[Action, str], Privilege]
    )

    def __getitem__(self, tab: Tab) -> TabState:
        """The state of ``tab``."""
        return self.tabs[tab]

    def privilege(self, tab: Tab, package: Package) -> str:
        """The Admin column text for ``package`` on ``tab``; a placeholder while it loads."""
        found = self.privileges.get((tab.action, package.id))
        return PRIVILEGE_PENDING if found is None else str(found)

    def missing_privileges(self, tab: Tab) -> list[Package]:
        """Packages on ``tab`` whose Admin column has not loaded yet."""
        action = tab.action
        return [p for p in self.tabs[tab].packages if (action, p.id) not in self.privileges]

    def load_installed(self, packages: list[Package]) -> None:
        """Fill the Updates and Installed tabs from one installed list."""
        self.tabs[Tab.INSTALLED].replace(packages)
        self.tabs[Tab.UPDATES].replace([p for p in packages if p.is_upgradable])

    @property
    def selected_count(self) -> int:
        """Selections across all tabs."""
        return sum(len(state.selection) for state in self.tabs.values())

    def requests(self) -> list[Request]:
        """Requests from every tab, upgrades first."""
        return [request for tab in Tab for request in self.tabs[tab].requests()]

    def clear_selections(self) -> None:
        """Forget every selection."""
        for state in self.tabs.values():
            state.selection.clear()

    def summary(self) -> str:
        """Short text such as ``2 Upgrade · 1 Uninstall``."""
        parts = [
            labels.SELECTION.format(count=len(state.selection), action=tab.action.label)
            for tab, state in self.tabs.items()
            if len(state.selection)
        ]
        return " · ".join(parts) if parts else labels.NOTHING_SELECTED
