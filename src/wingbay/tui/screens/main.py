"""Main screen: one package grid where changes are queued across packages, then reviewed."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from functools import partial
from typing import ClassVar, Final, cast, override

from rich.cells import cell_len
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Container, Horizontal, Vertical
from textual.content import Content
from textual.screen import Screen
from textual.timer import Timer
from textual.widgets import DataTable, Footer, Input, Static
from textual.worker import get_current_worker

from wingbay import labels, messages
from wingbay.history import HistoryEntry
from wingbay.packages import Action, CatalogError, Package, PackageDetails, ReleaseHistory
from wingbay.pins import Pin, PinCommand, PinError, PinKind
from wingbay.planning import PinRequest, Privilege, Request, Step, WingetCommand
from wingbay.runs import READ_SECONDS, Proposal, Retry, RunSummary
from wingbay.shared import AppError, CommandLine, DisplayText
from wingbay.tui.host import AppHost
from wingbay.tui.model import (
    LOCAL_SOURCE,
    GridState,
    Hints,
    Load,
    Queued,
    RowState,
    Rules,
    TypeFilter,
)
from wingbay.tui.screens.details import DetailsDialog
from wingbay.tui.screens.history import HistoryScreen
from wingbay.tui.screens.pin import PinChoice, PinDialog
from wingbay.tui.screens.pinned import ConfirmPinned, PinnedAnswer
from wingbay.tui.screens.review import ReviewScreen
from wingbay.tui.screens.run import RunScreen
from wingbay.tui.screens.summary import SummaryScreen
from wingbay.tui.widgets import FilterInput, LoadingBar, LoadingPanel, PackageTable, TitleBar, say

logger = logging.getLogger(__name__)

COLUMNS: Final = (("", "mark"), ("Name", "name"), ("ID", "id"), ("State", "state"),
                  ("Queue", "queue"), ("Installed", "installed"), ("Available", "available"),
                  ("Source", "source"), ("Admin", "admin"))  # fmt: skip
# Facts are read in small batches so a plan request never waits long behind them.
PRIVILEGE_BATCH: Final = 20
# Name and ID share the room the other columns leave, about 11 to 9.
FLEX: Final = {"name": 11, "id": 9}
# State and Admin keep room for their widest word, so they are never cut.
MINIMUMS: Final = {
    "admin": max(len(str(p)) for p in Privilege),
    "state": max(len(str(s)) for s in RowState),
}
# Name and ID may shrink this far on a narrow terminal before the grid scrolls sideways.
FLEX_FLOOR: Final = 8
# Seconds of typing pause before the text filter also searches the sources.
SEARCH_DELAY: Final = 0.6
# Seconds the cursor rests on a row before its description is read.
DETAIL_DELAY: Final = 0.2
# Seconds without a selection, queue, or cursor change before reading ahead for Review.
PREPARE_DELAY: Final = 0.2
NO_DESCRIPTION: Final = "No description available."
LOADING_DETAILS: Final = "Loading the description…"
TYPES: Final = tuple(TypeFilter)
EMPTY: Final = {
    TypeFilter.UPGRADES: "Everything is up to date.",
    TypeFilter.INSTALLED: "No installed packages found.",
    TypeFilter.PINNED: "No pins. Press p to queue a pin for the highlighted package.",
}
# Shown in place of the empty text until the installed list has loaded.
LOADING: Final = {
    TypeFilter.UPGRADES: "Loading updates…",
    TypeFilter.INSTALLED: "Loading installed packages…",
    TypeFilter.PINNED: "Loading pins…",
}
# Available and All list search results, so without filter text they say how to get some.
SEARCH_PROMPT: Final = {
    TypeFilter.AVAILABLE: "Press / and type to find packages that are not installed.",
    TypeFilter.ALL: "Press / and type to search installed and available packages.",
}
ONLY_QUEUED: Final = "Only queued packages show until then."
PLACEHOLDERS: Final = {
    TypeFilter.AVAILABLE: messages.FILTER_AVAILABLE,
    TypeFilter.ALL: messages.FILTER_ALL,
}
SEARCHING: Final = "Searching the sources…"
SEARCHING_FOR: Final = "Searching the sources for “{query}”…"
READING_INSTALLERS: Final = "Reading installer details…"
LOADING_PACKAGES: Final = "Loading packages…"
# What each filter says when its text matches nothing.
NO_MATCH: Final = {
    TypeFilter.INSTALLED: "No installed package matches “{query}”.",
    TypeFilter.UPGRADES: "No update matches “{query}”.",
    TypeFilter.PINNED: "No pin matches “{query}”.",
}
CLEAR_HINT: Final = "Escape on the list clears the filter."
NOTHING_FOUND: Final = {
    TypeFilter.AVAILABLE: "No package in the sources matches “{query}”.",
    TypeFilter.ALL: "No package matches “{query}”, installed or in the sources.",
}
ALL_INSTALLED: Final = (
    "Every package in the sources that matches “{query}” is installed already; "
    "All (5) lists installed packages too."
)
REMOTE_FAILED: Final = "The network sources could not be searched: {reason}."
NOTHING_QUEUED_NOTE: Final = (
    "Nothing is queued. Queue with u (upgrade), i (install), r (uninstall), or p (pin or unpin)."
)
# The keys that queue each step, for notes.
STEP_KEYS: Final = {
    Step.UPGRADE: "u",
    Step.INSTALL: "i",
    Step.UNINSTALL: "r",
    Step.PIN: "p",
    Step.UNPIN: "p",
}


class MainScreen(Screen[None]):
    """Pick packages in one grid, then upgrade, install, uninstall, pin, or unpin them."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("x", "toggle_row", "Select"),
        Binding("a", "select_all", "All", show=False),
        Binding("A", "select_all(True)", "All, Pinned Too", show=False),
        Binding("n", "select_none", "None", show=False),
        Binding("u", "queue('upgrade')", "Upgrade"),
        Binding("i", "queue('install')", "Install"),
        Binding("r", "queue('uninstall')", "Uninstall"),
        Binding("p", "pin", "Pin or Unpin"),
        Binding("P", "pin_options", "Pin Options", show=False),
        Binding("z", "dequeue", "Dequeue"),
        Binding("enter", "review", "Review", show=False),
        Binding("slash", "focus_filter", "Filter"),
        Binding("R", "refresh", "Refresh"),
        Binding("c", "copy_command", "Copy Command", show=False),
        Binding("d", "details", "Details"),
        Binding("h", "history", "History", show=False),
        Binding("comma", "settings", "Settings", key_display=","),
        Binding("1", "show_type('installed')", "Installed", show=False),
        Binding("2", "show_type('upgrades')", "Upgrades", show=False),
        Binding("3", "show_type('pinned')", "Pinned", show=False),
        Binding("4", "show_type('available')", "Available", show=False),
        Binding("5", "show_type('all')", "All", show=False),
        Binding("escape", "leave_filter", "Back", show=False),
        # Priority, so Tab switches the Type filter from the filter box too, not focus.
        Binding("tab", "cycle_type(1)", "Next Type", show=False, priority=True),
        Binding("shift+tab", "cycle_type(-1)", "Previous Type", show=False, priority=True),
    ]

    def __init__(self, start: TypeFilter = TypeFilter.INSTALLED) -> None:
        super().__init__()
        self.state = GridState()
        self.state.type = start
        self.search_delay = SEARCH_DELAY
        # A hint shown in place of the package line until the cursor moves.
        self._hint = ""
        self._loading = False
        # True while Review is being prepared.
        self._planning = False
        # Row keys shown in the grid, in order, with the mark each shows.
        self._shown: dict[str, str] = {}
        # The Queue cell each shown row shows.
        self._queue_cells: dict[str, str] = {}
        self._search_timer: Timer | None = None
        # The search running for each Type filter that searches, by its text.
        self._searches_running: dict[TypeFilter, str] = {}
        # The row each Type filter's cursor was on when the user left it.
        self._cursors: dict[TypeFilter, str] = {}
        self.detail_delay = DETAIL_DELAY
        self._detail_timer: Timer | None = None
        self.prepare_delay = PREPARE_DELAY
        self._prepare_timer: Timer | None = None
        self._preparing = False
        # What was last read ahead for Review, and when.
        self._prepared: tuple[object, ...] = ()
        self._prepared_at = 0.0
        # True while the cursor sits where a rebuild left it, not where the user put it.
        self._cursor_fresh = True

    @property
    def wingbay(self) -> AppHost:
        """The application, typed."""
        return cast("AppHost", self.app)

    @override
    def compose(self) -> ComposeResult:
        """Lay out the text filter, grid, package line, Type filter bar, and footer."""
        yield TitleBar()
        with Vertical(id="grid-pane"):
            yield FilterInput(placeholder=self._placeholder(), id="filter")
            yield Static(self._empty_text(), id="empty", classes="empty")
            with Container(id="grid-area"):
                yield PackageTable(
                    id="grid", zebra_stripes=True, flex=FLEX, minimums=MINIMUMS, floor=FLEX_FLOOR
                )
                yield LoadingPanel(self._loading_text(), id="loading")
        with Horizontal(id="info-line"):
            yield Static("", id="info")
            yield LoadingBar(id="info-loading")
        with Horizontal(id="bar"):
            yield Static("", id="types")
            yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        """Set up columns, then load packages in the background."""
        table = self._grid()
        for label, key in COLUMNS:
            table.add_column(label, key=key)
        table.focus()
        self.action_refresh()

    # Actions

    def action_refresh(self) -> None:
        """Reload installed packages and pins."""
        if self._loading:
            return
        self._loading = True
        self.state.start_loading()
        self.state.downloads.clear()
        self._render_empty()
        self._show_status()
        self.run_worker(self._load, thread=True, exclusive=True, group="load")

    def action_toggle_row(self) -> None:
        """Select or deselect the highlighted row."""
        package = self._highlighted()
        if package is None:
            return
        self.state.selection.toggle(package.id)
        self._update_mark(package)
        self._show_status()
        self._schedule_prepare()

    def action_select_all(self, everything: bool = False) -> None:  # noqa: FBT001, FBT002 - binding argument
        """Select every eligible visible row; ``everything`` takes pinned and unknown ones too."""
        self.state.selection.select_all(self.state.visible(), everything=everything)
        self._show_rows()

    def action_select_none(self) -> None:
        """Deselect every visible row."""
        self.state.selection.clear(self.state.visible())
        self._show_rows()

    def action_review(self) -> None:
        """Open Review for everything queued, in run order."""
        queue = self.state.queue
        if not len(queue):
            say(self.app, NOTHING_QUEUED_NOTE, warning=True)
            return
        self._propose(queue.requests(), unpins=queue.unpins(), pins=queue.pins())

    def action_queue(self, step: str) -> None:
        """Queue ``step`` for the selection (or highlighted row), or dequeue it when all have it.

        Pinned packages are confirmed first, once for the whole selection (ADR-0040).
        """
        chosen = Step(step)
        targets = self._targets()
        if not targets:
            say(
                self.app,
                f"Highlight or select packages to queue {chosen.value} first.",
                warning=True,
            )
            return
        pinned = self.state.unconfirmed(chosen, targets)
        if not pinned:
            self._queued(self.state.queue_step(chosen, targets))
            return
        others = len(self.state.eligible(chosen, targets).chosen) > len(pinned)
        self.app.push_screen(
            ConfirmPinned(chosen, [p.name for p in pinned], others=others),
            lambda answer: self._pinned_answered(chosen, targets, pinned, answer),
        )

    def action_dequeue(self) -> None:
        """Dequeue everything queued for the selection, or for the highlighted row."""
        targets = self._targets()
        removed = self.state.dequeue(targets)
        if not removed:
            say(self.app, "Nothing queued for these packages.", warning=True)
            return
        self.state.selection.clear()
        say(self.app, f"Dequeued {labels.counted(removed, 'change').lower()}.")
        self._show_rows()

    def action_copy_command(self) -> None:
        """Copy the WinGet command for the highlighted row's main action."""
        package = self._highlighted()
        if package is None:
            say(self.app, "Highlight a package first.", warning=True)
            return
        action = Rules.primary(package)
        if action is not None:
            command = WingetCommand.for_row(action, package)
        else:
            pin = self.state.pin_of(package) or Pin(package.id, PinKind.PINNING, package.source)
            command = CommandLine.join(PinCommand.remove(pin.package_id, pin.source))
        self.wingbay.desktop.copy(self.app, command)
        say(self.app, f"Copied: {command}")

    def action_history(self) -> None:
        """Show every change Wingbay made."""
        self.run_worker(self._read_history, thread=True, exclusive=True, group="history")

    def _read_history(self) -> None:
        entries = self.wingbay.service.history()
        self._hand(self._show_history, entries)

    def _show_history(self, entries: list[HistoryEntry]) -> None:
        self.app.push_screen(HistoryScreen(entries))

    def action_focus_filter(self) -> None:
        """Move focus to the text filter."""
        self.query_one("#filter", Input).focus()

    def action_leave_filter(self) -> None:
        """Leave the filter box for the grid; on the grid, clear the filter text.

        Clearing keeps the cursor on the same package when it is still listed.
        """
        box = self.query_one("#filter", Input)
        if not box.has_focus and box.value:
            box.value = ""
        self._grid().focus()

    def action_show_type(self, kind: str) -> None:
        """Show the rows of one Type filter and focus the grid."""
        self._set_type(TypeFilter(kind))
        self._grid().focus()

    def action_cycle_type(self, step: int) -> None:
        """Show the next (1) or previous (-1) Type filter, wrapping around."""
        index = TYPES.index(self.state.type)
        self.action_show_type(TYPES[(index + step) % len(TYPES)].value)

    def action_settings(self) -> None:
        """Open the Settings page."""
        self.wingbay.action_settings()

    def action_pin(self) -> None:
        """Queue a standard pin, or an unpin for pinned rows; dequeue it when all have it."""
        targets = self._pin_targets()
        if targets:
            self._queued(self.state.toggle_pin(targets))

    def action_pin_options(self) -> None:
        """Open the pin dialog, to pick the kind of pin, change it, or unpin."""
        targets = self._pin_targets()
        if not targets:
            return
        pinned = all(p.pinned for p in targets)
        split = self.state.pin_split(targets)
        if not split.chosen:
            say(self.app, split.note("pin"), warning=True)
            return
        packages = split.chosen
        # Start from the pin the first package has, else the one queued for it.
        entry = self.state.queue.entry(packages[0].id)
        pin = self.state.pin_of(packages[0]) or (entry.pin if entry is not None else None)
        current = pin.kind if pin is not None else PinKind.PINNING
        version = (pin.version or "") if pin is not None and pin.kind is PinKind.GATING else ""
        self.app.push_screen(
            PinDialog(
                [p.name for p in packages],
                current=current,
                version=version,
                note=split.note("pin"),
                pinned=pinned,
            ),
            lambda choice: self._pin_chosen(packages, choice),
        )

    def action_details(self) -> None:
        """Show everything known about the highlighted package."""
        package = self._highlighted()
        if package is None:
            say(self.app, "Highlight a package first.", warning=True)
            return
        read = None if package.source is None else partial(self._release_history, package)
        self.app.push_screen(
            DetailsDialog(
                package.id,
                package.name,
                self.facts_text(package),
                read,
                loading=self._reading_facts(package),
            )
        )
        if package.id not in self.state.details and package.source is not None:
            self._fetch_details(package)
        if self.state.downloads.get(package.id) is None and self._names_site(package):
            self.run_worker(lambda: self._download(package), thread=True, group="downloads")

    # Events

    def on_resize(self, _event: events.Resize) -> None:
        """Refit the Type filter bar's counts to the new width."""
        self._render_types()

    @on(events.ScreenSuspend)
    def _left(self) -> None:
        """Drop dequeued rows once another screen opens; dialogs about a row keep them."""
        staying = isinstance(self.app.screen, (ConfirmPinned, DetailsDialog, PinDialog))
        if not staying and self.state.dequeued and self._showing:
            self.state.forget_dequeued()
            self._show_rows()

    @on(DataTable.RowSelected)
    def _row_selected(self, _event: DataTable.RowSelected) -> None:
        """Enter on a row opens Review for the queue."""
        self.action_review()

    @on(Input.Changed, "#filter")
    def _filter_changed(self, event: Input.Changed) -> None:
        """Filter as the user types; on Available and All, search once typing pauses."""
        self.state.query = event.value
        self.state.forget_dequeued()
        self._schedule_search(event.value)
        self._show_rows()

    @on(Input.Submitted, "#filter")
    def _filter_submitted(self, event: Input.Submitted) -> None:
        """Search the sources now (Available and All), and move to the grid."""
        text = event.value.strip()
        kind = self.state.type
        if self._search_timer is not None:
            self._search_timer.stop()
            self._search_timer = None
        done = self.state.search is Load.LOADED and self.state.latest_query == text
        if kind.searches and text and not done and self._searches_running.get(kind) != text:
            self._start_search(kind, text)
        self._grid().focus()

    @on(FilterInput.Leave)
    def _filter_left(self, event: FilterInput.Leave) -> None:
        """Up or Down in the filter: focus the grid and move its cursor one row."""
        table = self._grid()
        table.focus()
        if table.row_count == 0:
            return
        row = 0 if self._cursor_fresh else table.cursor_row + event.step
        table.move_cursor(row=max(0, min(row, table.row_count - 1)))
        self._cursor_fresh = False

    @on(DataTable.RowHighlighted)
    def _row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        """Explain the highlighted row, and read its description once the cursor rests."""
        # A rebuild leaves the cursor on the first row; anywhere else, the user put it there.
        if event.cursor_row > 0 and event.data_table.has_focus:
            self._cursor_fresh = False
        self._show_status()
        self._schedule_details()
        self._schedule_prepare()

    # Workers (run in threads; hand results back to the UI thread)

    def _hand[**P](self, callback: Callable[P, None], /, *args: P.args, **kwargs: P.kwargs) -> None:
        """Hand a result to the UI thread; drop it once the screen is closing."""

        def show() -> None:
            if self._showing:
                callback(*args, **kwargs)

        self.app.call_from_thread(show)

    def _load(self) -> None:
        try:
            packages = self.wingbay.service.installed()
        except AppError as err:
            self._hand(self._load_failed, str(err))
            return
        try:
            pins, pin_error = self.wingbay.service.pins(), None
        except PinError as err:
            pins, pin_error = [], str(err)
        self._hand(self._loaded, packages, pins, pin_error)

    def _search(self, kind: TypeFilter, query: str) -> None:
        """Search the local sources, show their rows, then add the slower network sources.

        Results go to the Type filter that asked, whichever one shows by then.
        """
        service = self.wingbay.service
        try:
            packages = service.search(query)
        except AppError as err:
            self._hand(self._search_failed, kind, query, str(err))
            return
        self._hand(self._searched, kind, query, packages)
        if get_current_worker().is_cancelled:
            return
        try:
            remote, problem = service.search_remote(query), None
        except AppError as err:
            logger.info("Network sources unavailable for %r: %s", query, err)
            remote, problem = [], str(err)
        self._hand(self._searched_remote, kind, query, remote, problem)

    def _versions(self, kind: TypeFilter, query: str, packages: list[Package]) -> None:
        """Read the versions a search left out; the grid fills them in as they come."""
        found = self.wingbay.service.versions(packages)
        self._hand(self._versions_loaded, kind, query, found)

    def _details(self, package: Package) -> None:
        """Read what ``package`` is, for the package line and the details dialog."""
        try:
            found: PackageDetails | str = self.wingbay.service.details(package)
        except CatalogError as err:
            logger.info("No details for %s: %s", package.id, err)
            found = "The description could not be read."
        self._hand(self._details_loaded, package.id, found)

    def _release_history(self, package: Package) -> Iterator[ReleaseHistory]:
        """Yield ``package``'s release notes as they are read; keep them once complete."""
        key = (package.id, package.installed_version, ReleaseHistory.target(package))
        history = self.state.releases.get(key)
        if history is not None:
            yield history
            return
        for history in self.wingbay.service.release_history(package):
            yield history
        if history is not None:
            self.state.releases[key] = history

    def _download(self, package: Package) -> None:
        """Read where ``package``'s installer comes from, for the details dialog."""
        site = self.wingbay.service.download_site(package)
        self._hand(self._download_loaded, package.id, site)

    def _privileges(self, jobs: list[tuple[Action, list[Package]]]) -> None:
        """Read the Admin column in small batches, newest request first."""
        worker = get_current_worker()
        for action, packages in jobs:
            for start in range(0, len(packages), PRIVILEGE_BATCH):
                if worker.is_cancelled:
                    return
                batch = packages[start : start + PRIVILEGE_BATCH]
                try:
                    found = self.wingbay.service.privileges(action, batch)
                except AppError as err:
                    logger.info("Admin column unavailable: %s", err)
                    found = {}
                self._hand(self._privileges_loaded, action, batch, found)

    def _plan(
        self,
        requests: list[Request],
        unpins: list[Pin],
        pins: list[PinRequest],
        skipped: str,
    ) -> None:
        worker = get_current_worker()
        try:
            proposal = self.wingbay.service.propose(requests, unpins=unpins, pins=pins)
        except AppError as err:
            if not worker.is_cancelled:
                self._hand(self._plan_failed, str(err))
            return
        # A newer request replaced this one: it opens Review, once.
        if not worker.is_cancelled:
            self._hand(self._open_review, proposal, skipped)

    # UI-thread callbacks

    def _loaded(
        self,
        packages: list[Package],
        pins: list[Pin],
        pin_error: str | None,
    ) -> None:
        self._loading = False
        self._prepared = ()
        self.state.replace_installed(packages)
        self.state.replace_pins(pins, pin_error)
        dropped = self.state.revalidate_queue()
        if not self._showing:
            return
        self._show_rows(rebuild=True)
        self._load_privileges(packages, group="privileges-installed")
        if dropped:
            names = ", ".join(
                f"{step.label} {DisplayText.cell(p.name, limit=40)}" for p, step in dropped[:3]
            )
            more = f" and {len(dropped) - 3} more" if len(dropped) > 3 else ""  # noqa: PLR2004 - the three names shown just before
            self.notify(
                f"Dequeued what no longer applies: {names}{more}.", severity="warning", timeout=8
            )

    def _pinned_answered(
        self,
        step: Step,
        targets: list[Package],
        pinned: list[Package],
        answer: PinnedAnswer | None,
    ) -> None:
        """Queue what the user confirmed; going back queues nothing and keeps the selection."""
        if answer is PinnedAnswer.INCLUDE:
            self._queued(self.state.add_step(step, targets))
        elif answer is PinnedAnswer.SKIP:
            self._queued(self.state.skip_pinned(step, targets, pinned))

    def _pin_chosen(self, packages: list[Package], choice: PinChoice | None) -> None:
        if choice is None:
            return
        if choice.kind is None:
            self._queued(self.state.add_step(Step.UNPIN, packages))
            return
        request = PinRequest(packages[0], choice.kind, choice.version)
        self._queued(self.state.add_step(Step.PIN, packages, request))

    def _queued(self, queued: Queued) -> None:
        """Say what a queue key did, unless the Queue column shows it all; clear the selection."""
        if queued.split.chosen:
            self.state.selection.clear()
        message = queued.message()
        if message and not queued.speaks_for_itself:
            say(self.app, message, warning=bool(queued.split.skipped))
        self._show_rows()

    def _load_failed(self, message: str) -> None:
        self._loading = False
        error = f"Cannot read packages: {DisplayText.clean(message, limit=300)}"
        self.state.failed(f"{error}. Press R (Shift+R) to try again.")
        if self.state.pins_load is not Load.LOADED:
            self.state.replace_pins([], "the package list did not load")
        self._show_rows(rebuild=True)
        self._error(error)
        self._show_status("Press R (Shift+R) to try again.")

    def _searched(self, kind: TypeFilter, query: str, packages: list[Package]) -> None:
        if self.state.replace_found(query, packages, kind):
            self._searches_running[kind] = query
            found = self.state.search_of(kind).found
            self._show_rows(rebuild=kind is self.state.type)
            self._load_privileges(found, group=f"privileges-search-{kind}")
            self._load_versions(kind, query, found)
        elif self._searches_running.get(kind) == query:
            del self._searches_running[kind]

    def _searched_remote(
        self, kind: TypeFilter, query: str, packages: list[Package], problem: str | None
    ) -> None:
        """Add the network sources' rows to the search they belong to."""
        if self._searches_running.get(kind) == query:
            del self._searches_running[kind]
        if problem is not None:
            self.state.remote_failed(query, DisplayText.clean(problem, limit=200), kind)
        fresh = self.state.add_found(query, packages, kind)
        if not self._showing:
            return
        self._show_rows(rebuild=bool(fresh) and kind is self.state.type)
        if fresh:
            self._load_privileges(fresh, group=f"privileges-remote-{kind}")
            self._load_versions(kind, query, fresh)

    def _load_versions(self, kind: TypeFilter, query: str, packages: list[Package]) -> None:
        """Fill the Available column of search rows that came without a version."""
        missing = [p for p in packages if p.available_version is None]
        if not missing:
            return
        self.state.versions_pending.update(p.id for p in missing)
        for package in missing:
            if package.id in self._shown:
                self._grid().update_cell(package.id, "available", self.state.available(package))
        self.run_worker(
            lambda: self._versions(kind, query, missing),
            thread=True,
            group=f"versions-{kind}-{query}",
        )

    def _versions_loaded(self, kind: TypeFilter, query: str, found: dict[str, str]) -> None:
        changed = {p.id: p for p in self.state.fill_versions(query, found, kind)}
        if not self._showing:
            return
        table = self._grid()
        for package in self.state.search_of(kind).found:
            if package.id in self._shown:
                table.update_cell(package.id, "available", self.state.available(package))
        if changed:
            self._load_privileges(list(changed.values()), group="privileges-versions")

    def _search_failed(self, kind: TypeFilter, query: str, message: str) -> None:
        if self._searches_running.get(kind) == query:
            del self._searches_running[kind]
        error = f"Search failed: {DisplayText.clean(message, limit=300)}"
        if self.state.search_failed(query, error, kind):
            self._show_rows()
            self._error(error)

    def _load_privileges(self, packages: list[Package], *, group: str) -> None:
        """Start reading the Admin column for ``packages`` in the background."""
        jobs = self.state.missing_privileges(packages)
        if jobs:
            self.run_worker(
                lambda: self._privileges(jobs), thread=True, exclusive=True, group=group
            )

    def _privileges_loaded(
        self, action: Action, batch: list[Package], found: dict[str, Privilege]
    ) -> None:
        table = self._grid()
        for package in batch:
            value = found.get(package.id, Privilege.UNKNOWN)
            self.state.privileges[(action, package.id)] = value
            if package.id in self._shown and Rules.primary(package) is action:
                table.update_cell(package.id, "admin", str(value))

    def _error(self, message: str) -> None:
        self.notify(DisplayText.clean(message, limit=300), severity="error", timeout=8)

    def _propose(
        self,
        requests: list[Request],
        *,
        unpins: list[Pin] | None = None,
        pins: list[PinRequest] | None = None,
        skipped: str = "",
    ) -> None:
        self._planning = True
        self._show_status()
        self.run_worker(
            lambda: self._plan(requests, unpins or [], pins or [], skipped),
            thread=True,
            exclusive=True,
            group="plan",
        )

    def _plan_failed(self, message: str) -> None:
        self._planning = False
        self._show_status()
        self._error(message)

    def _open_review(self, proposal: Proposal, skipped: str = "") -> None:
        self._planning = False
        self._show_status()
        self.app.push_screen(ReviewScreen(proposal, skipped=skipped), self._reviewed)

    def _reviewed(self, proposal: Proposal | None) -> None:
        """Escape from Review keeps the queue; confirming runs it."""
        if proposal is not None:
            run = RunScreen(proposal)
            self.app.push_screen(run, lambda summary: self._ran(run, summary))

    def _ran(self, run: RunScreen, summary: RunSummary | None) -> None:
        if not self._showing:  # the app is closing
            return
        if summary is None:
            if run.declined:
                self._open_review(run.proposal)
            return
        self.state.selection.clear()
        self.state.queue.clear()
        self.action_refresh()
        self.app.push_screen(SummaryScreen(summary), self._summarized)

    def _summarized(self, retry: Retry | None) -> None:
        if retry is not None:
            self._propose(list(retry.requests), skipped=retry.left_out)

    # Search

    def _schedule_search(self, value: str) -> None:
        """On Available and All, search for ``value`` once typing pauses; forget it when empty."""
        kind = self.state.type
        if not kind.searches:
            return
        text = value.strip()
        if text and text == self.state.search_query and self.state.search is not Load.FAILED:
            return
        if self._search_timer is not None:
            self._search_timer.stop()
            self._search_timer = None
        if not text:
            self.state.clear_search(kind)
            return
        self.state.start_search(text, kind)
        self._search_timer = self.set_timer(
            self.search_delay, lambda: self._start_search(kind, text)
        )

    def _start_search(self, kind: TypeFilter, text: str) -> None:
        """Search the sources for ``text`` unless ``kind``'s filter has moved on."""
        self._search_timer = None
        if text != self.state.queries[kind].strip():
            return
        self.state.start_search(text, kind)
        self._searches_running[kind] = text
        self._render_empty()
        self._show_status()
        self.run_worker(
            lambda: self._search(kind, text), thread=True, exclusive=True, group=f"search-{kind}"
        )

    # Rendering

    def _placeholder(self) -> str:
        """What the empty text filter says for the current type."""
        return PLACEHOLDERS.get(self.state.type, messages.FILTER)

    def _set_type(self, kind: TypeFilter) -> None:
        """Show ``kind`` with its own filter text, search, and cursor row."""
        if kind is self.state.type:
            return
        self.state.forget_dequeued()
        if (current := self._highlighted()) is not None:
            self._cursors[self.state.type] = current.id
        if self._search_timer is not None:
            # A pending search stays with the type it was typed on.
            self._search_timer.stop()
            self._search_timer = None
            leaving = self.state.type
            text = self.state.queries[leaving].strip()
            if leaving.searches and text and self._searches_running.get(leaving) != text:
                self._start_search(leaving, text)
        self.state.type = kind
        box = self.query_one("#filter", Input)
        box.placeholder = self._placeholder()
        with box.prevent(Input.Changed):
            box.value = self.state.query
        self._show_rows(rebuild=True, cursor=self._cursors.get(kind))

    def _show_rows(self, *, rebuild: bool = False, cursor: str | None = None) -> None:
        """Show the visible rows, keeping the cursor row when possible.

        When the same rows stay visible (a selection or queue change), only
        changed marks and Queue cells are updated. Otherwise the grid is rebuilt: at 300 rows that
        takes a few milliseconds, while removing rows one by one is slower.
        """
        table = self._grid()
        state = self.state
        shown = self._shown
        visible = state.visible()
        if not rebuild and shown and [p.id for p in visible] == list(shown):
            for package in visible:
                mark = state.mark(package)
                if shown[package.id] != mark:
                    table.update_cell(package.id, "mark", mark)
                    shown[package.id] = mark
                queued = state.queued(package)
                if self._queue_cells.get(package.id) != queued:
                    table.update_cell(package.id, "queue", queued)
                    self._queue_cells[package.id] = queued
        else:
            current = self._highlighted()
            wanted = cursor if cursor is not None else current.id if current is not None else None
            fresh = self._cursor_fresh
            table.clear()
            shown.clear()
            self._queue_cells.clear()
            for package in visible:
                table.add_row(*self._cells(package), key=package.id)
                shown[package.id] = state.mark(package)
                self._queue_cells[package.id] = state.queued(package)
            kept = False
            if wanted is not None and wanted in shown:
                table.move_cursor(row=table.get_row_index(wanted))
                kept = True
            self._cursor_fresh = fresh or not kept
        self._render_types()
        self._render_empty()
        self._show_status()
        self._schedule_prepare()

    def _render_types(self) -> None:
        """Show the Type filter bar: each filter's key, name, and row count.

        Available and All count only once they list something. A click on a filter picks it.
        """
        self.query_one("#types", Static).update(self.type_bar())

    def type_bar(self) -> Content:
        """The Type filter bar's text, with the current filter highlighted.

        A terminal too narrow for every count shows only the current filter's,
        or none.
        """
        counts = self.state.counts()
        # Both halves of the bar have a one-cell margin at each end.
        room = self.size.width - cell_len(self.state.summary()) - 4
        for counted in (tuple(TypeFilter), (self.state.type,)):
            bar = self._type_items(counts, counted)
            if bar.cell_length <= room:
                return bar
        return self._type_items(counts, ())

    def _type_items(
        self, counts: dict[TypeFilter, int], counted: tuple[TypeFilter, ...]
    ) -> Content:
        """Every filter's key and name, with the row count of those in ``counted``."""
        parts: list[Content] = []
        for kind in TypeFilter:
            idle = (
                kind.searches
                and not counts[kind]
                and self.state.search_of(kind).search is Load.IDLE
            )
            text = (
                labels.TYPE_ITEM.format(key=kind.key, label=kind.label)
                if idle or self.state.load is not Load.LOADED or kind not in counted
                else labels.TYPE_COUNTED.format(key=kind.key, label=kind.label, count=counts[kind])
            )
            style = "bold reverse $primary" if kind is self.state.type else ""
            item = Content.styled(f" {text} ", style)
            parts.append(item.stylize(f"@click=screen.show_type('{kind.value}')"))
        return Content("").join(parts)

    def _empty_text(self) -> str:
        """What the grid says with no rows once nothing is loading: why it is empty."""
        state = self.state
        if state.type is TypeFilter.PINNED and state.pin_error is not None:
            return f"Pins are unavailable: {DisplayText.clean(state.pin_error, limit=300)}"
        if state.load is Load.FAILED and state.type is not TypeFilter.AVAILABLE:
            return state.error
        query = DisplayText.clean(state.query.strip(), limit=40)
        if state.type.searches:
            return self._search_text(query)
        if query:
            return f"{NO_MATCH[state.type].format(query=query)} {CLEAR_HINT}"
        return EMPTY[state.type]

    def _search_text(self, query: str) -> str:
        """The Available and All empty text: a prompt, an error, or no match.

        Each case reads differently: no text yet, a failed search with its
        reason, nothing found (naming the text), or, on Available, matches that
        are all installed.
        """
        state = self.state
        search = state.search_of()
        if not query:
            prompt = SEARCH_PROMPT[state.type]
            return f"{prompt} {ONLY_QUEUED}" if self._shown else prompt
        if search.search is Load.FAILED:
            return search.search_error
        if state.type is TypeFilter.AVAILABLE and search.matched:
            text = ALL_INSTALLED.format(query=query)
        else:
            text = NOTHING_FOUND[state.type].format(query=query)
        if search.remote_error:
            return f"{text} {REMOTE_FAILED.format(reason=search.remote_error)}"
        return text

    def _loading_text(self) -> str | None:
        """What the current type's rows are waiting for, or None when nothing more is coming."""
        state = self.state
        if not state.type.searches:
            return LOADING[state.type] if state.load in {Load.IDLE, Load.LOADING} else None
        if state.needs_text or not self._searching:
            return None
        return SEARCHING_FOR.format(query=DisplayText.clean(state.query.strip(), limit=40))

    def _render_empty(self) -> None:
        """Say why the grid has no rows: still loading, in its middle, or a reason above it."""
        bare = self._grid().row_count == 0
        loading = self._loading_text() if bare else None
        self.query_one("#loading", LoadingPanel).show(loading)
        empty = self.query_one("#empty", Static)
        empty.update(self._empty_text())
        empty.display = loading is None and (bare or self.state.needs_text)

    def _cells(self, package: Package) -> tuple[str, ...]:
        return (
            self.state.mark(package),
            DisplayText.cell(package.name),
            DisplayText.cell(package.id),
            str(RowState.of(package)),
            self.state.queued(package),
            DisplayText.cell(package.installed_version),
            self.state.available(package),
            DisplayText.cell(package.source) or LOCAL_SOURCE,
            self.state.privilege(package),
        )

    def _update_mark(self, package: Package) -> None:
        mark = self.state.mark(package)
        if package.id in self._shown:
            self._grid().update_cell(package.id, "mark", mark)
            self._shown[package.id] = mark

    def _show_status(self, message: str | None = None) -> None:
        """Show what is selected and queued, and the package line or ``message`` over it."""
        self._hint = message or ""
        self.query_one("#status", Static).update(self.state.summary())
        self._render_info()

    @property
    def _searching(self) -> bool:
        """True while either phase of a search runs."""
        kind = self.state.type
        return self.state.search is Load.LOADING or kind in self._searches_running

    # Reading ahead for Review (ADR-0044)

    def _schedule_prepare(self) -> None:
        """Read ahead for Review once the user pauses with something selected or queued."""
        if self._prepare_timer is not None:
            self._prepare_timer.stop()
            self._prepare_timer = None
        if len(self.state.queue) or len(self.state.selection):
            self._prepare_timer = self.set_timer(self.prepare_delay, self._prepare)

    def _prepare(self) -> None:
        """Start reading ahead, unless that runs already or is done and still current."""
        self._prepare_timer = None
        if self._loading or self._preparing or not self._showing:
            return
        queue = self.state.queue
        requests, unpins, pins = self.state.likely_requests(), queue.unpins(), queue.pins()
        wanted = (*requests, *unpins, *pins)
        now = time.monotonic()
        if not wanted or (wanted == self._prepared and now - self._prepared_at < READ_SECONDS):
            return
        self._preparing, self._prepared, self._prepared_at = True, wanted, now
        self.run_worker(
            lambda: self._read_ahead(requests, unpins, pins), thread=True, group="prepare"
        )

    def _read_ahead(
        self, requests: list[Request], unpins: list[Pin], pins: list[PinRequest]
    ) -> None:
        self.wingbay.service.prepare(requests, unpins=unpins, pins=pins)
        self._hand(self._read_ahead_done)

    def _read_ahead_done(self) -> None:
        """Go on with what changed during the read."""
        self._preparing = False
        self._prepare()

    # Details

    def _schedule_details(self) -> None:
        """Read the highlighted row's description once the cursor rests on it."""
        if self._detail_timer is not None:
            self._detail_timer.stop()
            self._detail_timer = None
        package = self._highlighted()
        self._render_info()
        if package is None or package.id in self.state.details or package.source is None:
            return
        self._detail_timer = self.set_timer(self.detail_delay, lambda: self._fetch_details(package))

    def _fetch_details(self, package: Package) -> None:
        """Start reading ``package``'s description unless the cursor has moved on."""
        if self._detail_timer is not None:
            self._detail_timer.stop()
            self._detail_timer = None
        if not self._showing:
            return
        highlighted = self._highlighted()
        if highlighted is None or highlighted.id != package.id:
            return
        self.run_worker(
            lambda: self._details(package), thread=True, exclusive=True, group="details"
        )

    def _details_loaded(self, package_id: str, found: PackageDetails | str) -> None:
        self.state.details[package_id] = found
        if not self._showing:
            return
        self._render_info()
        self._refresh_dialog(package_id)

    def _download_loaded(self, package_id: str, site: str | None) -> None:
        self.state.downloads[package_id] = site
        if self._showing:
            self._refresh_dialog(package_id)

    def _refresh_dialog(self, package_id: str) -> None:
        """Show what was just read about ``package_id`` if its details are open."""
        dialog = self.app.screen
        highlighted = self._highlighted()
        if (
            isinstance(dialog, DetailsDialog)
            and highlighted is not None
            and highlighted.id == dialog.package_id == package_id
        ):
            dialog.show(self.facts_text(highlighted), loading=self._reading_facts(highlighted))

    def _reading_facts(self, package: Package) -> bool:
        """Whether the description or the download site is still on its way."""
        description = package.source is not None and package.id not in self.state.details
        site = self._names_site(package) and package.id not in self.state.downloads
        return description or site

    def _render_info(self) -> None:
        """Show one line under the grid: what is loading, or what the highlighted package is."""
        busy = self._busy_text()
        text = busy or self._hint
        info = self.query_one("#info", Static)
        info.update(Content(text) if text else self.info_text(self._highlighted()))
        info.set_class(bool(busy), "-loading")
        bar = self.query_one("#info-loading", LoadingBar)
        if busy:
            bar.start()
        else:
            bar.stop()

    def _busy_text(self) -> str:
        """What is being read while rows show; the grid itself says it while it has none."""
        if self._planning:
            return READING_INSTALLERS
        if self._grid().row_count == 0 and self._loading_text() is not None:
            return ""
        if self._loading:
            return LOADING_PACKAGES
        return SEARCHING if self._searching else ""

    def info_text(self, package: Package | None) -> Content:
        """One line about ``package``: name, publisher, why a skips it, and description."""
        if package is None:
            return Content("")
        name = Content.styled(DisplayText.cell(package.name, limit=80), "bold")
        hint = Hints.of(package, self.state.pin_of(package))
        found = self.state.details.get(package.id)
        publisher = found.publisher if isinstance(found, PackageDetails) else None
        parts = [name]
        if publisher is not None:
            stated = f" · {DisplayText.cell(publisher, limit=60)}"
            parts.append(Content.styled(stated, "$text-muted"))
        parts.append(" — ")
        if hint is not None:
            parts.extend([Content.styled(hint, "$text-warning"), " "])
        return Content.assemble(*parts, self._description(package, limit=300))

    def facts_text(self, package: Package) -> Content:
        """Everything known about ``package``, for the details dialog."""
        found = self.state.details.get(package.id)
        read = found if isinstance(found, PackageDetails) else PackageDetails()
        hint = Hints.of(package, self.state.pin_of(package))
        facts = [
            (labels.DETAIL_ID, package.id),
            (labels.DETAIL_STATE, str(RowState.of(package))),
            (labels.DETAIL_INSTALLED, package.installed_version),
            (labels.DETAIL_AVAILABLE, package.available_version),
            (labels.DETAIL_SOURCE, package.source or LOCAL_SOURCE),
            (labels.DETAIL_PUBLISHER, read.publisher),
            (labels.DETAIL_DOWNLOAD, self._download_text(package)),
            (labels.DETAIL_HOMEPAGE, read.homepage),
            (labels.DETAIL_LICENSE, read.license_text),
        ]
        lines = [self._description(package, limit=2000), Content("")]
        if hint is not None:
            lines.extend([Content.styled(hint, "$text-warning"), Content("")])
        lines.extend(
            Content.assemble(
                Content.styled(f"{label + ':':<11}", "$text-muted"),
                DisplayText.cell(value, limit=200),
            )
            for label, value in facts
            if value is not None and value.strip()
        )
        if read.publisher is not None and self._names_site(package):
            note = Content.styled(messages.PUBLISHER_UNVERIFIED, "$text-muted")
            lines.extend([Content(""), note])
        return Content("\n").join(lines)

    def _names_site(self, package: Package) -> bool:
        """Whether a package's download site tells anything: the Store hosts its own."""
        return not package.is_local_only and not package.is_msstore

    def _download_text(self, package: Package) -> str | None:
        """Where the installer comes from, or what stands in for it until that is known."""
        if package.is_local_only:
            return None
        if package.is_msstore:
            return labels.MICROSOFT_STORE
        if package.id not in self.state.downloads:
            return messages.DOWNLOAD_READING
        return self.state.downloads[package.id] or messages.DOWNLOAD_UNKNOWN

    def _description(self, package: Package, *, limit: int) -> Content:
        """The package's description, or a muted note while there is none."""
        found = self.state.details.get(package.id)
        if package.source is None:
            return Content(NO_DESCRIPTION)
        if found is None:
            return Content.styled(LOADING_DETAILS, "$text-muted")
        if isinstance(found, str):
            return Content.styled(found, "$text-muted")
        return Content(DisplayText.cell(found.description, limit=limit) or NO_DESCRIPTION)

    # Lookups

    @property
    def _showing(self) -> bool:
        """False once the screen is closing: its widgets go one by one."""
        return all(
            self.query(part)
            for part in (
                "#grid",
                "#empty",
                "#loading",
                "#info",
                "#info-loading",
                "#types",
                "#status",
            )
        )

    def _grid(self) -> DataTable[str]:
        return self.query_one("#grid", DataTable)

    def _targets(self) -> list[Package]:
        """Selected rows, or the highlighted one when none are."""
        return self.state.targets(self._highlighted())

    def _pin_targets(self) -> list[Package]:
        """What the pin keys act on; says so when there is nothing."""
        targets = self._targets()
        if not targets:
            say(self.app, "Highlight or select packages to pin or unpin.", warning=True)
        return targets

    def _highlighted(self) -> Package | None:
        table = self._grid()
        if table.row_count == 0:
            return None
        try:
            key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        except Exception:  # noqa: BLE001 - an empty or stale cursor means no row
            return None
        wanted = key.value
        return next((p for p in self.state.rows() if p.id == wanted), None)
