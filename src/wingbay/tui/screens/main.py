"""Main screen: Updates, Installed, and Search tabs with multi-select."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, ClassVar, Final, cast, override

from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import (
    DataTable,
    Footer,
    Input,
    Static,
    TabbedContent,
    TabPane,
)
from textual.worker import get_current_worker

from wingbay.core.commands import WingetCommand
from wingbay.core.planner import Request
from wingbay.core.ports import BrokerState
from wingbay.core.service import Proposal
from wingbay.exceptions import AppError
from wingbay.models import DisplayText, Package, Privilege, RunSummary
from wingbay.tui.model import HINTS, MainState, Tab, TabState
from wingbay.tui.screens.review import ReviewScreen
from wingbay.tui.screens.run import RunScreen
from wingbay.tui.screens.summary import SummaryScreen
from wingbay.tui.widgets import PackageTable, TitleBar

if TYPE_CHECKING:
    from wingbay.tui.app import WingbayApp

logger = logging.getLogger(__name__)

COLUMNS: Final = (("", "mark"), ("Name", "name"), ("Id", "id"), ("Installed", "installed"),
                  ("Available", "available"), ("Source", "source"), ("Admin", "admin"),
                  ("Status", "status"))  # fmt: skip
# Facts are read in small batches so a plan request never waits long behind them.
PRIVILEGE_BATCH: Final = 20
# Below this width, Name and Id share what the fixed-width columns leave.
WIDE: Final = 140
FIXED_WIDTHS: Final = {"mark": 1, "installed": 9, "available": 9, "source": 7, "admin": 10,
                       "status": 11}  # fmt: skip
# Admin and Status fill in after the rows, so they never size to their content.
ALWAYS_FIXED: Final = ("mark", "admin", "status")
MIN_TEXT_WIDTH: Final = 12
PLACEHOLDERS: Final = {
    Tab.UPDATES: "Filter updates  (/)",
    Tab.INSTALLED: "Filter installed packages  (/)",
    Tab.SEARCH: "Search the sources, then press Enter",
}
EMPTY: Final = {
    Tab.UPDATES: "Everything is up to date.",
    Tab.INSTALLED: "No installed packages found.",
    Tab.SEARCH: "Type a search and press Enter.",
}


class MainScreen(Screen[None]):
    """Pick packages on three tabs, then review."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("space", "toggle_row", "Select"),
        Binding("a", "select_all", "All"),
        Binding("n", "select_none", "None"),
        Binding("i", "invert", "Invert", show=False),
        Binding("enter", "review", "Review", show=False),
        Binding("slash", "focus_filter", "Filter"),
        Binding("f5,ctrl+r", "refresh", "Refresh"),
        Binding("c", "copy_command", "Copy winget command", show=False),
        Binding("1", "show_tab('updates')", "Updates", show=False),
        Binding("2", "show_tab('installed')", "Installed", show=False),
        Binding("3", "show_tab('search')", "Search", show=False),
        Binding("escape", "leave_filter", "Back", show=False),
        # Priority, so Tab switches views from the filter box too, not focus.
        Binding("tab", "cycle_tab(1)", "Next view", show=False, priority=True),
        Binding("shift+tab", "cycle_tab(-1)", "Previous view", show=False, priority=True),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.state = MainState()
        self._broker = BrokerState.NOT_INSTALLED
        self._loading = False
        # Row keys shown in each table, in order, with the mark each shows.
        self._shown: dict[Tab, dict[str, str]] = {tab: {} for tab in Tab}
        self._widths: dict[str, int | None] | None = None

    @property
    def wingbay(self) -> WingbayApp:
        """The application, typed."""
        return cast("WingbayApp", self.app)

    @override
    def compose(self) -> ComposeResult:
        """Lay out the tabs, status line, and footer."""
        yield TitleBar()
        with TabbedContent(initial=Tab.UPDATES.value, id="tabs"):
            for tab in Tab:
                with TabPane(tab.label, id=tab.value), Vertical():
                    yield Input(placeholder=PLACEHOLDERS[tab], id=f"filter-{tab.value}")
                    table = PackageTable(
                        id=f"table-{tab.value}", cursor_type="row", zebra_stripes=True
                    )
                    yield table
                    yield Static(EMPTY[tab], id=f"empty-{tab.value}", classes="empty")
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        """Set up columns, then load packages in the background."""
        self._fit_columns(self.app.size.width)
        self._table(Tab.UPDATES).focus()
        self.action_refresh()

    # Actions

    def action_refresh(self) -> None:
        """Reload installed packages and the broker state."""
        if self._loading:
            return
        self._loading = True
        for tab in (Tab.UPDATES, Tab.INSTALLED):
            self._table(tab).loading = True
        self._show_status("Loading packages…")
        self.run_worker(self._load, thread=True, exclusive=True, group="load")

    def action_toggle_row(self) -> None:
        """Select or deselect the highlighted row."""
        tab = self._tab()
        package = self._highlighted(tab)
        if package is None:
            return
        self.state[tab].selection.toggle(package.id)
        self._update_mark(tab, package)
        self._show_status()

    def action_select_all(self) -> None:
        """Select every eligible visible row (pinned and unknown-version rows stay)."""
        tab = self._tab()
        state = self.state[tab]
        state.selection.select_all(state.visible())
        self._render_tab(tab)

    def action_select_none(self) -> None:
        """Deselect every visible row."""
        tab = self._tab()
        state = self.state[tab]
        state.selection.clear(state.visible())
        self._render_tab(tab)

    def action_invert(self) -> None:
        """Invert the selection of eligible visible rows."""
        tab = self._tab()
        state = self.state[tab]
        state.selection.invert(state.visible())
        self._render_tab(tab)

    def action_copy_command(self) -> None:
        """Copy the winget command for the highlighted row's action."""
        tab = self._tab()
        package = self._highlighted(tab)
        if package is None:
            self.notify("Highlight a package first.", severity="warning")
            return
        command = WingetCommand.for_row(tab.action, package)
        self.wingbay.desktop.copy(self.app, command)
        self.notify(f"Copied: {command}")

    def action_focus_filter(self) -> None:
        """Move focus to the filter or search box."""
        self.query_one(f"#filter-{self._tab().value}", Input).focus()

    def action_leave_filter(self) -> None:
        """Return focus to the table."""
        self._table(self._tab()).focus()

    def action_show_tab(self, tab: str) -> None:
        """Switch tabs."""
        self.query_one(TabbedContent).active = tab
        self._table(Tab(tab)).focus()
        self._show_status()

    def action_cycle_tab(self, step: int) -> None:
        """Show the next (1) or previous (-1) view, wrapping around."""
        tabs = list(Tab)
        self.action_show_tab(tabs[(tabs.index(self._tab()) + step) % len(tabs)].value)

    def action_review(self) -> None:
        """Build a plan from every tab's selection and open Review."""
        requests = self.state.requests()
        if not requests:
            self.notify(
                "Select packages first: Space selects, A selects all.",
                severity="warning",
            )
            return
        self._propose(requests)

    # Events

    @on(DataTable.RowSelected)
    def _row_selected(self, _event: DataTable.RowSelected) -> None:
        """Enter on a row opens Review."""
        self.action_review()

    @on(Input.Changed)
    def _filter_changed(self, event: Input.Changed) -> None:
        """Filter the tab as the user types (Search filters only on Enter)."""
        tab = self._tab_of(event.input)
        if tab is not Tab.SEARCH:
            self.state[tab].query = event.value
            self._render_tab(tab)

    @on(Input.Submitted)
    def _filter_submitted(self, event: Input.Submitted) -> None:
        """Run a search, or move from the filter to the table."""
        tab = self._tab_of(event.input)
        if tab is Tab.SEARCH and event.value.strip():
            self._table(tab).loading = True
            self._show_status(f"Searching for {event.value.strip()}…")
            self.run_worker(
                lambda: self._search(event.value),
                thread=True,
                exclusive=True,
                group="search",
            )
        self._table(tab).focus()

    @on(TabbedContent.TabActivated)
    def _tab_changed(self, _event: TabbedContent.TabActivated) -> None:
        self._show_status()

    def on_resize(self, event: events.Resize) -> None:
        """Refit the columns so Admin and Status stay visible on narrow terminals."""
        if self._fit_columns(event.size.width):
            for tab in Tab:
                self._render_tab(tab, rebuild=True)

    @on(DataTable.RowHighlighted)
    def _row_highlighted(self, _event: DataTable.RowHighlighted) -> None:
        """Explain a pinned or unknown-version row when it is highlighted."""
        self._show_status()

    # Workers (run in threads; hand results back to the UI thread)

    def _load(self) -> None:
        try:
            packages = self.wingbay.service.installed()
            broker = self.wingbay.service.broker_state()
        except AppError as err:
            self.app.call_from_thread(self._load_failed, str(err))
            return
        self.app.call_from_thread(self._loaded, packages, broker)

    def _search(self, query: str) -> None:
        try:
            packages = self.wingbay.service.search(query)
        except AppError as err:
            self.app.call_from_thread(self._search_failed, str(err))
            return
        self.app.call_from_thread(self._searched, packages)

    def _privileges(self, jobs: list[tuple[Tab, list[Package]]]) -> None:
        """Read the Admin column in small batches, newest request first."""
        worker = get_current_worker()
        for tab, packages in jobs:
            for start in range(0, len(packages), PRIVILEGE_BATCH):
                if worker.is_cancelled:
                    return
                batch = packages[start : start + PRIVILEGE_BATCH]
                try:
                    found = self.wingbay.service.privileges(tab.action, batch)
                except AppError as err:
                    logger.info("Admin column unavailable: %s", err)
                    found = {}
                self.app.call_from_thread(self._privileges_loaded, tab, batch, found)

    def _plan(self, requests: list[Request]) -> None:
        try:
            proposal = self.wingbay.service.propose(requests)
        except AppError as err:
            self.app.call_from_thread(self._error, str(err))
            return
        self.app.call_from_thread(self._open_review, proposal)

    # UI-thread callbacks

    def _loaded(self, packages: list[Package], broker: BrokerState) -> None:
        self._loading = False
        self._broker = broker
        self.state.load_installed(packages)
        for tab in (Tab.UPDATES, Tab.INSTALLED):
            self._table(tab).loading = False
            self._render_tab(tab, rebuild=True)
        self._show_status()
        self._load_privileges(Tab.UPDATES, Tab.INSTALLED)

    def _load_failed(self, message: str) -> None:
        self._loading = False
        for tab in (Tab.UPDATES, Tab.INSTALLED):
            self._table(tab).loading = False
        self._error(f"Cannot read packages: {message}")
        self._show_status("Press F5 to try again.")

    def _searched(self, packages: list[Package]) -> None:
        self.state[Tab.SEARCH].replace(packages)
        self._table(Tab.SEARCH).loading = False
        self._render_tab(Tab.SEARCH, rebuild=True)
        self._show_status()
        self._load_privileges(Tab.SEARCH)

    def _search_failed(self, message: str) -> None:
        self._table(Tab.SEARCH).loading = False
        self._error(f"Search failed: {message}")

    def _load_privileges(self, *tabs: Tab) -> None:
        """Start reading the Admin column for ``tabs`` in the background."""
        jobs = [(tab, self.state.missing_privileges(tab)) for tab in tabs]
        if any(packages for _, packages in jobs):
            group = "privileges-search" if tabs == (Tab.SEARCH,) else "privileges-installed"
            self.run_worker(
                lambda: self._privileges(jobs), thread=True, exclusive=True, group=group
            )

    def _privileges_loaded(
        self, tab: Tab, batch: list[Package], found: dict[str, Privilege]
    ) -> None:
        table = self._table(tab)
        shown = self._shown[tab]
        for package in batch:
            value = found.get(package.id, Privilege.UNKNOWN)
            self.state.privileges[(tab.action, package.id)] = value
            if package.id in shown:
                table.update_cell(package.id, "admin", str(value))

    def _error(self, message: str) -> None:
        self.notify(DisplayText.clean(message, limit=300), severity="error", timeout=8)

    def _propose(self, requests: list[Request]) -> None:
        self._show_status("Reading installer details…")
        self.run_worker(lambda: self._plan(requests), thread=True, exclusive=True, group="plan")

    def _open_review(self, proposal: Proposal) -> None:
        self._show_status()
        self.app.push_screen(ReviewScreen(proposal), self._reviewed)

    def _reviewed(self, proposal: Proposal | None) -> None:
        if proposal is not None:
            self.app.push_screen(RunScreen(proposal), self._ran)

    def _ran(self, summary: RunSummary | None) -> None:
        if summary is None:
            return
        self.state.clear_selections()
        self.action_refresh()
        self.app.push_screen(SummaryScreen(summary), self._summarized)

    def _summarized(self, retry: list[Request] | None) -> None:
        if retry is not None and len(retry) > 0:
            self._propose(retry)

    # Rendering

    def _render_tab(self, tab: Tab, *, rebuild: bool = False) -> None:
        """Show one tab's visible rows, keeping the cursor row when possible.

        When the same rows stay visible (a selection change), only changed
        marks are updated. Otherwise the table is rebuilt: at 300 rows that
        takes a few milliseconds, while removing rows one by one is slower.
        """
        table = self._table(tab)
        state = self.state[tab]
        shown = self._shown[tab]
        visible = state.visible()
        if not rebuild and shown and [p.id for p in visible] == list(shown):
            for package in visible:
                mark = state.mark(package)
                if shown[package.id] != mark:
                    table.update_cell(package.id, "mark", mark)
                    shown[package.id] = mark
        else:
            current = self._highlighted(tab)
            table.clear()
            shown.clear()
            for package in visible:
                table.add_row(*self._cells(state, package), key=package.id)
                shown[package.id] = state.mark(package)
            if current is not None and current.id in shown:
                table.move_cursor(row=table.get_row_index(current.id))
        empty = self.query_one(f"#empty-{tab.value}", Static)
        empty.display = not visible and not table.loading
        if state.query and not visible:
            empty.update(f"No packages match “{DisplayText.clean(state.query, limit=40)}”.")
        else:
            empty.update(EMPTY[tab])
        self._show_status()

    def _cells(self, state: TabState, package: Package) -> tuple[str, ...]:
        return (
            state.mark(package),
            DisplayText.cell(package.name),
            DisplayText.cell(package.id),
            DisplayText.cell(package.installed_version),
            DisplayText.cell(package.available_version),
            DisplayText.cell(package.source) or "local",
            self.state.privilege(state.tab, package),
            state.status(package),
        )

    def _update_mark(self, tab: Tab, package: Package) -> None:
        mark = self.state[tab].mark(package)
        self._table(tab).update_cell(package.id, "mark", mark)
        self._shown[tab][package.id] = mark

    def _show_status(self, message: str | None = None) -> None:
        if message is None and self._loading:
            message = "Loading packages…"
        if message is None:
            broker = {
                BrokerState.READY: "broker ready: one UAC prompt per run",
                BrokerState.NOT_INSTALLED: "no broker: admin items prompt one by one",
                BrokerState.HASH_MISMATCH: "broker outdated: run 'wingbay broker install'",
                BrokerState.UNSUPPORTED: "broker unsupported here",
            }[self._broker]
            tab = self._tab()
            highlighted = self._highlighted(tab)
            hint = HINTS.get(self.state[tab].status(highlighted)) if highlighted else None
            shown = len(self.state[tab].visible())
            message = hint or f"{self.state.summary()}  ·  {shown} shown  ·  {broker}"
        self.query_one("#status", Static).update(message)

    @staticmethod
    def column_widths(width: int) -> dict[str, int | None]:
        """Column widths for a terminal ``width``; None sizes a column to its content."""
        if width >= WIDE:
            return {key: FIXED_WIDTHS[key] if key in ALWAYS_FIXED else None for _, key in COLUMNS}
        padding = 2 * len(COLUMNS) + 2  # cell padding plus the scrollbar
        room = max(2 * MIN_TEXT_WIDTH, width - sum(FIXED_WIDTHS.values()) - padding)
        name = max(MIN_TEXT_WIDTH, room * 11 // 20)
        return {**FIXED_WIDTHS, "name": name, "id": max(MIN_TEXT_WIDTH, room - name)}

    def _fit_columns(self, width: int) -> bool:
        """Set the columns for ``width``; return True when they changed."""
        widths = self.column_widths(width)
        if widths == self._widths:
            return False
        self._widths = widths
        for tab in Tab:
            table = self._table(tab)
            table.clear(columns=True)
            self._shown[tab].clear()
            for label, key in COLUMNS:
                table.add_column(label, key=key, width=widths[key])
        return True

    # Lookups

    def _tab(self) -> Tab:
        active = self.query_one(TabbedContent).active
        return Tab(active) if active else Tab.UPDATES

    def _table(self, tab: Tab) -> DataTable[str]:
        return self.query_one(f"#table-{tab.value}", DataTable)

    @staticmethod
    def _tab_of(widget: Input) -> Tab:
        return Tab((widget.id or "filter-updates").removeprefix("filter-"))

    def _highlighted(self, tab: Tab) -> Package | None:
        table = self._table(tab)
        if table.row_count == 0:
            return None
        try:
            key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        except Exception:  # noqa: BLE001 - an empty or stale cursor means no row
            return None
        wanted = key.value
        return next((p for p in self.state[tab].packages if p.id == wanted), None)
