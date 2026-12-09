"""Main screen: one package grid where changes are queued across packages, then reviewed."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, ClassVar, Final, cast, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.content import Content
from textual.screen import Screen
from textual.timer import Timer
from textual.widgets import DataTable, Footer, Input, Static
from textual.worker import get_current_worker

from wingbay import labels
from wingbay.core.commands import WingetCommand
from wingbay.core.pins import Pin, PinKind
from wingbay.core.planner import Request
from wingbay.core.ports import BrokerState
from wingbay.core.queue import PinRequest
from wingbay.core.service import Proposal
from wingbay.exceptions import AppError, CatalogError, PinError
from wingbay.models import (
    Action,
    DisplayText,
    Package,
    PackageDetails,
    Privilege,
    RunSummary,
    Step,
)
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
from wingbay.tui.screens.pin import PinChoice, PinDialog
from wingbay.tui.screens.review import ReviewScreen
from wingbay.tui.screens.run import RunScreen
from wingbay.tui.screens.summary import SummaryScreen
from wingbay.tui.widgets import FilterInput, PackageTable, TitleBar

if TYPE_CHECKING:
    from wingbay.tui.app import WingbayApp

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
NO_DESCRIPTION: Final = "No description available."
LOADING_DETAILS: Final = "Loading the description…"
TYPES: Final = tuple(TypeFilter)
EMPTY: Final = {
    TypeFilter.ALL: "No installed packages found.",
    TypeFilter.UPGRADES: "Everything is up to date.",
    TypeFilter.INSTALLED: "No installed packages found.",
    TypeFilter.PINNED: "No pins. Press p to queue a pin for the highlighted package.",
}
# Shown in place of the empty text until the installed list has loaded.
LOADING: Final = {
    TypeFilter.ALL: "Loading installed packages…",
    TypeFilter.UPGRADES: "Loading updates…",
    TypeFilter.INSTALLED: "Loading installed packages…",
    TypeFilter.PINNED: "Loading pins…",
}
SEARCH_PROMPT: Final = "Type a name and press Enter to search the sources."
SEARCHING: Final = "Searching the sources…"
NOTHING_QUEUED_NOTE: Final = (
    "Nothing is queued. Press u, i, or r to queue an upgrade, install, or uninstall, "
    "or p or P to queue a pin or unpin."
)
# The keys that queue each step, for notes.
STEP_KEYS: Final = {
    Step.UPGRADE: "u",
    Step.INSTALL: "i",
    Step.UNINSTALL: "r",
    Step.PIN: "p",
    Step.UNPIN: "P",
}
BROKER: Final = {
    BrokerState.READY: labels.BROKER_READY,
    BrokerState.NOT_INSTALLED: labels.BROKER_MISSING,
    BrokerState.HASH_MISMATCH: labels.BROKER_OUTDATED,
    BrokerState.UNSUPPORTED: labels.BROKER_UNSUPPORTED,
}


class MainScreen(Screen[None]):
    """Pick packages in one grid, then upgrade, install, uninstall, pin, or unpin them."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("space", "toggle_row", "Select"),
        Binding("a", "select_all", "All", show=False),
        Binding("n", "select_none", "None", show=False),
        Binding("u", "queue('upgrade')", "Upgrade"),
        Binding("i", "queue('install')", "Install"),
        Binding("r", "queue('uninstall')", "Uninstall"),
        Binding("p", "pin", "Pin"),
        Binding("P", "queue('unpin')", "Unpin"),
        Binding("x,backspace", "dequeue", "Dequeue", key_display="x"),
        Binding("enter", "review", "Review", show=False),
        Binding("slash", "focus_filter", "Filter"),
        Binding("f5,ctrl+r", "refresh", "Refresh", show=False),
        Binding("c", "copy_command", "Copy Command", show=False),
        Binding("1", "show_type('all')", "All", show=False),
        Binding("2", "show_type('upgrades')", "Upgrades", show=False),
        Binding("3", "show_type('installed')", "Installed", show=False),
        Binding("4", "show_type('pinned')", "Pinned", show=False),
        Binding("5", "show_type('available')", "Available", show=False),
        Binding("escape", "leave_filter", "Back", show=False),
        # Priority, so Tab switches the Type filter from the filter box too, not focus.
        Binding("tab", "cycle_type(1)", "Next Type", show=False, priority=True),
        Binding("shift+tab", "cycle_type(-1)", "Previous Type", show=False, priority=True),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.state = GridState()
        self.search_delay = SEARCH_DELAY
        self._broker = BrokerState.NOT_INSTALLED
        self._loading = False
        # Row keys shown in the grid, in order, with the mark each shows.
        self._shown: dict[str, str] = {}
        # The Queue cell each shown row shows.
        self._queue_cells: dict[str, str] = {}
        self._search_timer: Timer | None = None
        self._running_search: str | None = None
        self.detail_delay = DETAIL_DELAY
        self._detail_timer: Timer | None = None
        # True while the cursor sits where a rebuild left it, not where the user put it.
        self._cursor_fresh = True

    @property
    def wingbay(self) -> WingbayApp:
        """The application, typed."""
        return cast("WingbayApp", self.app)

    @override
    def compose(self) -> ComposeResult:
        """Lay out the text filter, grid, details, Type filter bar, status line, and footer."""
        yield TitleBar()
        with Vertical(id="grid-pane"):
            yield FilterInput(placeholder=labels.FILTER, id="filter")
            yield PackageTable(
                id="grid", zebra_stripes=True, flex=FLEX, minimums=MINIMUMS, floor=FLEX_FLOOR
            )
            yield Static(self._empty_text(), id="empty", classes="empty")
        yield Static("", id="details")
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
        """Reload installed packages, pins, and the broker state."""
        if self._loading:
            return
        self._loading = True
        self.state.start_loading()
        self._grid().loading = True
        self._render_empty()
        self._show_status("Loading packages…")
        self.run_worker(self._load, thread=True, exclusive=True, group="load")

    def action_toggle_row(self) -> None:
        """Select or deselect the highlighted row."""
        package = self._highlighted()
        if package is None:
            return
        self.state.selection.toggle(package.id)
        self._update_mark(package)
        self._show_status()

    def action_select_all(self) -> None:
        """Select every eligible visible row (pinned and unknown-version rows stay)."""
        self.state.selection.select_all(self.state.visible())
        self._show_rows()

    def action_select_none(self) -> None:
        """Deselect every visible row."""
        self.state.selection.clear(self.state.visible())
        self._show_rows()

    def action_review(self) -> None:
        """Open Review for everything queued, in run order."""
        queue = self.state.queue
        if not len(queue):
            self.notify(NOTHING_QUEUED_NOTE, severity="warning", timeout=8)
            return
        self._propose(queue.requests(), unpins=queue.unpins(), pins=queue.pins())

    def action_queue(self, step: str) -> None:
        """Queue ``step`` for the selection (or the highlighted row), or dequeue it."""
        chosen = Step(step)
        targets = self._targets()
        if not targets:
            self.notify(
                f"Highlight or select packages to queue {chosen.value} first.", severity="warning"
            )
            return
        self._queued(self.state.toggle_step(chosen, targets))

    def action_dequeue(self) -> None:
        """Dequeue everything queued for the selection, or for the highlighted row."""
        targets = self._targets()
        removed = self.state.dequeue(targets)
        if not removed:
            self.notify("Nothing queued for these packages.", severity="warning")
            return
        self.state.selection.clear()
        self.notify(f"Dequeued {labels.counted(removed, 'change').lower()}.")
        self._show_rows()

    def action_copy_command(self) -> None:
        """Copy the WinGet command for the highlighted row's main action."""
        package = self._highlighted()
        if package is None:
            self.notify("Highlight a package first.", severity="warning")
            return
        action = Rules.primary(package)
        if action is not None:
            command = WingetCommand.for_row(action, package)
        else:
            pin = self.state.pin_of(package) or Pin(package.id, PinKind.PINNING, package.source)
            command = WingetCommand.join(WingetCommand.pin_remove(pin.package_id, pin.source))
        self.wingbay.desktop.copy(self.app, command)
        self.notify(f"Copied: {command}")

    def action_focus_filter(self) -> None:
        """Move focus to the text filter."""
        self.query_one("#filter", Input).focus()

    def action_leave_filter(self) -> None:
        """Return focus to the grid."""
        self._grid().focus()

    def action_show_type(self, kind: str) -> None:
        """Show the rows of one Type filter and focus the grid."""
        self._set_type(TypeFilter(kind))
        self._grid().focus()

    def action_cycle_type(self, step: int) -> None:
        """Show the next (1) or previous (-1) Type filter, wrapping around."""
        index = TYPES.index(self.state.type)
        self.action_show_type(TYPES[(index + step) % len(TYPES)].value)

    def action_pin(self) -> None:
        """Queue a pin for the selection after choosing its kind; dequeue queued pins."""
        targets = self._targets()
        if not targets:
            self.notify("Highlight or select packages to queue a pin.", severity="warning")
            return
        queued, split = self.state.eligible(Step.PIN, targets)
        if queued:
            self._queued(self.state.toggle_step(Step.PIN, queued))
        if not split.chosen:
            if not queued:
                self.notify(split.note("pin"), severity="warning", timeout=8)
            return
        packages = split.chosen
        pin = self.state.pin_of(packages[0])
        current = pin.kind if pin is not None else PinKind.PINNING
        version = pin.version if pin is not None and pin.kind is PinKind.GATING else ""
        self.app.push_screen(
            PinDialog(
                [p.name for p in packages],
                current=current,
                version=version,
                note=split.note("pin"),
            ),
            lambda choice: self._pin_chosen(packages, choice),
        )

    # Events

    @on(DataTable.RowSelected)
    def _row_selected(self, _event: DataTable.RowSelected) -> None:
        """Enter on a row opens Review for the queue."""
        self.action_review()

    @on(Input.Changed, "#filter")
    def _filter_changed(self, event: Input.Changed) -> None:
        """Filter as the user types, and search the sources once typing pauses."""
        self.state.query = event.value
        self._schedule_search(event.value)
        self._show_rows()

    @on(Input.Submitted, "#filter")
    def _filter_submitted(self, event: Input.Submitted) -> None:
        """Search the sources now, and move to the grid."""
        text = event.value.strip()
        if self._search_timer is not None:
            self._search_timer.stop()
            self._search_timer = None
        done = self.state.search is Load.LOADED and self.state.latest_query == text
        if text and not done and self._running_search != text:
            self._start_search(text)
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

    # Workers (run in threads; hand results back to the UI thread)

    def _load(self) -> None:
        try:
            packages = self.wingbay.service.installed()
            broker = self.wingbay.service.broker_state()
        except AppError as err:
            self.app.call_from_thread(self._load_failed, str(err))
            return
        try:
            pins, pin_error = self.wingbay.service.pins(), None
        except PinError as err:
            pins, pin_error = [], str(err)
        self.app.call_from_thread(self._loaded, packages, broker, pins, pin_error)

    def _search(self, query: str) -> None:
        """Search the local sources, show their rows, then add the slower network sources."""
        service = self.wingbay.service
        try:
            packages = service.search(query)
        except AppError as err:
            self.app.call_from_thread(self._search_failed, query, str(err))
            return
        self.app.call_from_thread(self._searched, query, packages)
        if get_current_worker().is_cancelled:
            return
        try:
            remote = service.search_remote(query)
        except AppError as err:
            logger.info("Network sources unavailable for %r: %s", query, err)
            remote = []
        self.app.call_from_thread(self._searched_remote, query, remote)

    def _versions(self, query: str, packages: list[Package]) -> None:
        """Read the versions a search left out; the grid fills them in as they come."""
        found = self.wingbay.service.versions(packages)
        self.app.call_from_thread(self._versions_loaded, query, found)

    def _details(self, package: Package) -> None:
        """Read what ``package`` is, for the detail area."""
        try:
            found: PackageDetails | str = self.wingbay.service.details(package)
        except CatalogError as err:
            logger.info("No details for %s: %s", package.id, err)
            found = "The description could not be read."
        self.app.call_from_thread(self._details_loaded, package.id, found)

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
                self.app.call_from_thread(self._privileges_loaded, action, batch, found)

    def _plan(self, requests: list[Request], unpins: list[Pin], pins: list[PinRequest]) -> None:
        try:
            proposal = self.wingbay.service.propose(requests, unpins=unpins, pins=pins)
        except AppError as err:
            self.app.call_from_thread(self._error, str(err))
            return
        self.app.call_from_thread(self._open_review, proposal)

    # UI-thread callbacks

    def _loaded(
        self,
        packages: list[Package],
        broker: BrokerState,
        pins: list[Pin],
        pin_error: str | None,
    ) -> None:
        self._loading = False
        self._broker = broker
        self.state.replace_installed(packages)
        self.state.replace_pins(pins, pin_error)
        dropped = self.state.revalidate_queue()
        self._grid().loading = False
        self._show_rows(rebuild=True)
        self._load_privileges(packages, group="privileges-installed")
        if dropped:
            names = ", ".join(
                f"{step.label} {DisplayText.cell(p.name, limit=40)}" for p, step in dropped[:3]
            )
            more = f" and {len(dropped) - 3} more" if len(dropped) > 3 else ""  # noqa: PLR2004
            self.notify(
                f"Dequeued what no longer applies: {names}{more}.", severity="warning", timeout=8
            )

    def _pin_chosen(self, packages: list[Package], choice: PinChoice | None) -> None:
        if choice is None:
            return
        request = PinRequest(packages[0], choice.kind, choice.version)
        self._queued(self.state.toggle_step(Step.PIN, packages, request))

    def _queued(self, queued: Queued) -> None:
        """Show what a queue key did, and clear the selection once anything changed."""
        if queued.split.chosen:
            self.state.selection.clear()
        severity = "warning" if queued.split.skipped else "information"
        message = queued.message()
        if message:
            self.notify(message, severity=severity, timeout=8 if queued.split.skipped else 4)
        self._show_rows()

    def _load_failed(self, message: str) -> None:
        self._loading = False
        error = f"Cannot read packages: {DisplayText.clean(message, limit=300)}"
        self.state.failed(f"{error}. Press F5 to try again.")
        if self.state.pins_load is not Load.LOADED:
            self.state.replace_pins([], "the package list did not load")
        self._grid().loading = False
        self._show_rows(rebuild=True)
        self._error(error)
        self._show_status("Press F5 to try again.")

    def _searched(self, query: str, packages: list[Package]) -> None:
        if self.state.replace_found(query, packages):
            self._running_search = query
            self._show_rows(rebuild=True)
            self._load_privileges(self.state.found, group="privileges-search")
            self._load_versions(query, self.state.found)
        elif self._running_search == query:
            self._running_search = None

    def _searched_remote(self, query: str, packages: list[Package]) -> None:
        """Add the network sources' rows to the search they belong to."""
        if self._running_search == query:
            self._running_search = None
        fresh = self.state.add_found(query, packages)
        if not self._showing:
            return
        self._show_rows(rebuild=bool(fresh))
        if fresh:
            self._load_privileges(fresh, group="privileges-remote")
            self._load_versions(query, fresh)

    def _load_versions(self, query: str, packages: list[Package]) -> None:
        """Fill the Available column of search rows that came without a version."""
        missing = [p for p in packages if p.available_version is None]
        if not missing:
            return
        self.state.versions_pending.update(p.id for p in missing)
        for package in missing:
            if package.id in self._shown:
                self._grid().update_cell(package.id, "available", self.state.available(package))
        self.run_worker(
            lambda: self._versions(query, missing), thread=True, group=f"versions-{query}"
        )

    def _versions_loaded(self, query: str, found: dict[str, str]) -> None:
        changed = {p.id: p for p in self.state.fill_versions(query, found)}
        if not self._showing:
            return
        table = self._grid()
        for package in self.state.found:
            if package.id in self._shown:
                table.update_cell(package.id, "available", self.state.available(package))
        if changed:
            self._load_privileges(list(changed.values()), group="privileges-versions")

    def _search_failed(self, query: str, message: str) -> None:
        if self._running_search == query:
            self._running_search = None
        error = f"Search failed: {DisplayText.clean(message, limit=300)}"
        if self.state.search_failed(query, error):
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
    ) -> None:
        self._show_status("Reading installer details…")
        self.run_worker(
            lambda: self._plan(requests, unpins or [], pins or []),
            thread=True,
            exclusive=True,
            group="plan",
        )

    def _open_review(self, proposal: Proposal) -> None:
        self._show_status()
        self.app.push_screen(ReviewScreen(proposal), self._reviewed)

    def _reviewed(self, proposal: Proposal | None) -> None:
        """Escape from Review keeps the queue; confirming runs it."""
        if proposal is not None:
            self.app.push_screen(RunScreen(proposal), self._ran)

    def _ran(self, summary: RunSummary | None) -> None:
        if summary is None:
            return
        self.state.selection.clear()
        self.state.queue.clear()
        self.action_refresh()
        self.app.push_screen(SummaryScreen(summary), self._summarized)

    def _summarized(self, retry: list[Request] | None) -> None:
        if retry is not None and len(retry) > 0:
            self._propose(retry)

    # Search

    def _schedule_search(self, value: str) -> None:
        """Search the sources for ``value`` once typing pauses; forget it when empty."""
        text = value.strip()
        if text and text == self.state.search_query and self.state.search is not Load.FAILED:
            return
        if self._search_timer is not None:
            self._search_timer.stop()
            self._search_timer = None
        if not text:
            self.state.clear_search()
            return
        self.state.start_search(text)
        self._search_timer = self.set_timer(self.search_delay, lambda: self._start_search(text))

    def _start_search(self, text: str) -> None:
        """Search the sources for ``text`` unless the filter has moved on."""
        self._search_timer = None
        if text != self.state.query.strip():
            return
        self.state.start_search(text)
        self._running_search = text
        self._render_empty()
        self._show_status()
        self.run_worker(lambda: self._search(text), thread=True, exclusive=True, group="search")

    # Rendering

    def _set_type(self, kind: TypeFilter) -> None:
        self.state.type = kind
        self._show_rows()

    def _show_rows(self, *, rebuild: bool = False) -> None:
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
            fresh = self._cursor_fresh
            table.clear()
            shown.clear()
            self._queue_cells.clear()
            for package in visible:
                table.add_row(*self._cells(package), key=package.id)
                shown[package.id] = state.mark(package)
                self._queue_cells[package.id] = state.queued(package)
            kept = False
            if current is not None and current.id in shown:
                table.move_cursor(row=table.get_row_index(current.id))
                kept = True
            self._cursor_fresh = fresh or not kept
        self._render_types()
        self._render_empty()
        self._show_status()

    def _render_types(self) -> None:
        """Show the Type filter bar: each filter's key, name, and row count.

        Available counts only after a search. A click on a filter picks it.
        """
        self.query_one("#types", Static).update(self.type_bar())

    def type_bar(self) -> Content:
        """The Type filter bar's text, with the current filter highlighted."""
        counts = self.state.counts()
        parts: list[Content] = []
        for kind in TypeFilter:
            idle = kind is TypeFilter.AVAILABLE and self.state.search is Load.IDLE
            text = (
                labels.TYPE_ITEM.format(key=kind.key, label=kind.label)
                if idle or self.state.load is not Load.LOADED
                else labels.TYPE_COUNTED.format(key=kind.key, label=kind.label, count=counts[kind])
            )
            style = "bold reverse $primary" if kind is self.state.type else ""
            item = Content.styled(f" {text} ", style)
            parts.append(item.stylize(f"@click=screen.show_type('{kind.value}')"))
        return Content(" ").join(parts)

    def _empty_text(self) -> str:
        """What the grid says with no rows: loading, an error, a search prompt, or empty."""
        state = self.state
        query = DisplayText.clean(state.query.strip(), limit=40)
        if state.type is TypeFilter.AVAILABLE:
            return self._search_text(query)
        if state.type is TypeFilter.PINNED and state.pin_error is not None:
            return f"Pins are unavailable: {DisplayText.clean(state.pin_error, limit=300)}"
        if state.load is Load.FAILED:
            return state.error
        if state.load in {Load.IDLE, Load.LOADING}:
            return LOADING[state.type]
        if query:
            searching = f" {SEARCHING}" if self._searching else ""
            return f"No packages match “{query}”.{searching}"
        return EMPTY[state.type]

    def _search_text(self, query: str) -> str:
        """The Available empty text: a prompt, progress, an error, or no match."""
        state = self.state
        if not query:
            return SEARCH_PROMPT
        if state.search is Load.FAILED:
            return state.search_error
        if state.search is Load.LOADED and not self._searching:
            return f"Every package in the sources that matches “{query}” is installed."
        return SEARCHING

    def _render_empty(self) -> None:
        """Show the empty text when the grid shows no rows."""
        empty = self.query_one("#empty", Static)
        empty.update(self._empty_text())
        empty.display = self._grid().row_count == 0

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
        if message is None and self._loading:
            message = "Loading packages…"
        if message is None:
            highlighted = self._highlighted()
            hint = (
                Hints.of(highlighted, self.state.pin_of(highlighted))
                if highlighted is not None
                else None
            )
            shown = labels.SHOWN.format(count=len(self._shown))
            tail = SEARCHING if self._searching else BROKER[self._broker]
            parts = (self.state.queue_summary(), self.state.summary(), shown, tail)
            message = "  ·  ".join(parts)
            if hint is not None:
                queued = len(self.state.queue)
                message = f"{self.state.queue_summary()}  ·  {hint}" if queued else hint
        self.query_one("#status", Static).update(message)

    @property
    def _searching(self) -> bool:
        """True while either phase of a search runs."""
        return self.state.search is Load.LOADING or self._running_search is not None

    # Details

    def _schedule_details(self) -> None:
        """Read the highlighted row's description once the cursor rests on it."""
        if self._detail_timer is not None:
            self._detail_timer.stop()
            self._detail_timer = None
        package = self._highlighted()
        self._render_details(package)
        if package is None or package.id in self.state.details or package.source is None:
            return
        self._detail_timer = self.set_timer(self.detail_delay, lambda: self._fetch_details(package))

    def _fetch_details(self, package: Package) -> None:
        """Start reading ``package``'s description unless the cursor has moved on."""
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
        highlighted = self._highlighted()
        if highlighted is not None and highlighted.id == package_id:
            self._render_details(highlighted)

    def _render_details(self, package: Package | None) -> None:
        """Show what the highlighted package is: description, publisher, and homepage."""
        self.query_one("#details", Static).update(self.details_text(package))

    def details_text(self, package: Package | None) -> Content:
        """Two lines about ``package``; empty when no row is highlighted."""
        if package is None:
            return Content("")
        name = Content.styled(DisplayText.cell(package.name, limit=80), "bold")
        found = self.state.details.get(package.id)
        if package.source is None:
            return Content.assemble(name, " — ", NO_DESCRIPTION)
        if found is None:
            return Content.assemble(name, " — ", Content.styled(LOADING_DETAILS, "$text-muted"))
        if isinstance(found, str):
            return Content.assemble(name, " — ", Content.styled(found, "$text-muted"))
        description = DisplayText.cell(found.description, limit=300) or NO_DESCRIPTION
        facts = [
            (labels.DETAIL_PUBLISHER, found.publisher),
            (labels.DETAIL_HOMEPAGE, found.homepage),
            (labels.DETAIL_LICENSE, found.license),
        ]
        line = Content("  ·  ").join(
            Content.assemble(Content.styled(f"{label}: ", "$text-muted"), DisplayText.cell(value))
            for label, value in facts
            if value is not None and value.strip()
        )
        return Content.assemble(name, " — ", description, "\n", line)

    # Lookups

    @property
    def _showing(self) -> bool:
        """False once the screen is closing and its widgets are gone."""
        return bool(self.query("#grid"))

    def _grid(self) -> DataTable[str]:
        return self.query_one("#grid", DataTable)

    def _targets(self) -> list[Package]:
        """Selected rows, or the highlighted one when none are."""
        return self.state.targets(self._highlighted())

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
