"""Main screen: Updates, Installed, Search, and Pins tabs with multi-select."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, ClassVar, Final, cast, override

from textual import on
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

from wingbay import labels
from wingbay.core.commands import WingetCommand
from wingbay.core.pins import Pin, PinKind, PinOutcome
from wingbay.core.planner import Request
from wingbay.core.ports import BrokerState
from wingbay.core.service import Proposal
from wingbay.exceptions import AppError, PinError
from wingbay.models import DisplayText, Package, Privilege, RunSummary
from wingbay.tui.model import (
    HINTS,
    STATUS_UNKNOWN_VERSION,
    Load,
    MainState,
    Tab,
    TabState,
)
from wingbay.tui.screens.pin import ConfirmUnpin, PinChoice, PinDialog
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
# Name and Id share the room the other columns leave, about 11 to 9.
FLEX: Final = {"name": 11, "id": 9}
# Admin and Status fill in after the rows, so they keep room for their widest word.
MINIMUMS: Final = {
    "admin": max(len(str(p)) for p in Privilege),
    "status": len(STATUS_UNKNOWN_VERSION),
}
PLACEHOLDERS: Final = {
    Tab.UPDATES: labels.FILTER_UPDATES,
    Tab.INSTALLED: labels.FILTER_INSTALLED,
    Tab.SEARCH: "Search the sources, then press Enter",
}
PINS: Final = "pins"
VIEWS: Final = (*(tab.value for tab in Tab), PINS)
PIN_COLUMNS: Final = (("", "mark"), ("Name", "name"), ("Id", "id"), ("Installed", "installed"),
                      ("Source", "source"), ("Pin", "kind"), ("Range", "range"))  # fmt: skip
NO_PINS: Final = "No pins. On Updates or Installed, press P to pin a package."
EMPTY: Final = {
    Tab.UPDATES: "Everything is up to date.",
    Tab.INSTALLED: "No installed packages found.",
    Tab.SEARCH: "Type a search and press Enter.",
}
# Shown in place of the empty text until a tab's list has loaded.
LOADING: Final = {
    Tab.UPDATES: "Loading updates…",
    Tab.INSTALLED: "Loading installed packages…",
    Tab.SEARCH: "Searching the sources…",
}
LOADING_PINS: Final = "Loading pins…"
BROKER: Final = {
    BrokerState.READY: labels.BROKER_READY,
    BrokerState.NOT_INSTALLED: labels.BROKER_MISSING,
    BrokerState.HASH_MISMATCH: labels.BROKER_OUTDATED,
    BrokerState.UNSUPPORTED: labels.BROKER_UNSUPPORTED,
}


class MainScreen(Screen[None]):
    """Pick packages on three tabs, then review; manage pins on the fourth."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("space", "toggle_row", "Select"),
        Binding("a", "select_all", "All"),
        Binding("n", "select_none", "None"),
        Binding("i", "invert", "Invert", show=False),
        Binding("enter", "review", "Review", show=False),
        Binding("slash", "focus_filter", "Filter"),
        Binding("f5,ctrl+r", "refresh", "Refresh"),
        Binding("p", "pin", "Pin"),
        Binding("P", "unpin", "Unpin", show=False),
        Binding("c", "copy_command", "Copy Command", show=False),
        Binding("1", "show_tab('updates')", "Updates", show=False),
        Binding("2", "show_tab('installed')", "Installed", show=False),
        Binding("3", "show_tab('search')", "Search", show=False),
        Binding("4", "show_tab('pins')", "Pins", show=False),
        Binding("escape", "leave_filter", "Back", show=False),
        # Priority, so Tab switches views from the filter box too, not focus.
        Binding("tab", "cycle_tab(1)", "Next View", show=False, priority=True),
        Binding("shift+tab", "cycle_tab(-1)", "Previous View", show=False, priority=True),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.state = MainState()
        self._broker = BrokerState.NOT_INSTALLED
        self._loading = False
        # Row keys shown in each table, in order, with the mark each shows.
        self._shown: dict[Tab, dict[str, str]] = {tab: {} for tab in Tab}
        self.pins: list[Pin] = []
        self.pin_selection: set[str] = set()
        self._pin_error: str | None = None
        self._pins_load = Load.LOADING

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
                    yield PackageTable(
                        id=f"table-{tab.value}", zebra_stripes=True, flex=FLEX, minimums=MINIMUMS
                    )
                    yield Static(self._empty_text(tab), id=f"empty-{tab.value}", classes="empty")
            with TabPane("Pins", id=PINS), Vertical():
                yield PackageTable(id="table-pins", zebra_stripes=True, flex=FLEX)
                yield Static(LOADING_PINS, id="empty-pins", classes="empty")
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        """Set up columns, then load packages in the background."""
        for tab in Tab:
            table = self._table(tab)
            for label, key in COLUMNS:
                table.add_column(label, key=key)
        pins = self._pin_table()
        for label, key in PIN_COLUMNS:
            pins.add_column(label, key=key)
        self._table(Tab.UPDATES).focus()
        self.action_refresh()

    # Actions

    def action_refresh(self) -> None:
        """Reload installed packages and the broker state."""
        if self._loading:
            return
        self._loading = True
        for tab in (Tab.UPDATES, Tab.INSTALLED):
            self.state[tab].start_loading()
            self._table(tab).loading = True
            self._render_empty(tab)
        self._show_status("Loading packages…")
        self.run_worker(self._load, thread=True, exclusive=True, group="load")

    def action_toggle_row(self) -> None:
        """Select or deselect the highlighted row."""
        if self._on_pins():
            pin = self._highlighted_pin()
            if pin is not None:
                self.pin_selection.symmetric_difference_update({self.pin_key(pin)})
                self._render_pins()
            return
        tab = self._tab()
        package = self._highlighted(tab)
        if package is None:
            return
        selecting = package.id not in self.state[tab].selection
        if selecting and tab is Tab.UPDATES and package.pinned and not self._may_upgrade(package):
            return
        self.state[tab].selection.toggle(package.id)
        self._update_mark(tab, package)
        self._show_status()

    def _may_upgrade(self, package: Package) -> bool:
        """Whether a pinned package can be upgraded explicitly; explain when it cannot.

        A Pinning pin only keeps a package out of "upgrade all", so an explicit
        upgrade still runs. Blocking and Gating pins make WinGet refuse this
        update, so the row is not selected and the way out is named.
        """
        pin = next((p for p in self.pins if p.package_id.casefold() == package.id.casefold()), None)
        if pin is None or pin.kind is PinKind.PINNING:
            return True
        name = DisplayText.cell(package.name)
        self.notify(
            f"{name} has a {pin.kind.label} pin, so WinGet will not upgrade it to "
            f"{package.available_version}. Press P to unpin it first.",
            severity="warning",
        )
        return False

    def action_select_all(self) -> None:
        """Select every eligible visible row (pinned and unknown-version rows stay)."""
        if self._on_pins():
            self.pin_selection = {self.pin_key(pin) for pin in self.pins}
            self._render_pins()
            return
        tab = self._tab()
        state = self.state[tab]
        state.selection.select_all(state.visible())
        self._render_tab(tab)

    def action_select_none(self) -> None:
        """Deselect every visible row."""
        if self._on_pins():
            self.pin_selection.clear()
            self._render_pins()
            return
        tab = self._tab()
        state = self.state[tab]
        state.selection.clear(state.visible())
        self._render_tab(tab)

    def action_invert(self) -> None:
        """Invert the selection of eligible visible rows."""
        if self._on_pins():
            self.pin_selection = {self.pin_key(p) for p in self.pins} - self.pin_selection
            self._render_pins()
            return
        tab = self._tab()
        state = self.state[tab]
        state.selection.invert(state.visible())
        self._render_tab(tab)

    def action_copy_command(self) -> None:
        """Copy the winget command for the highlighted row's action."""
        if self._on_pins():
            pin = self._highlighted_pin()
            if pin is not None:
                command = WingetCommand.join(WingetCommand.pin_remove(pin.package_id, pin.source))
                self.wingbay.desktop.copy(self.app, command)
                self.notify(f"Copied: {command}")
            return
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
        if self._on_pins():
            self.notify("Pins have no filter.")
            return
        self.query_one(f"#filter-{self._tab().value}", Input).focus()

    def action_leave_filter(self) -> None:
        """Return focus to the table."""
        self._view_table().focus()

    def action_show_tab(self, tab: str) -> None:
        """Switch tabs."""
        self.query_one(TabbedContent).active = tab
        self._view_table().focus()
        self._show_status()

    def action_cycle_tab(self, step: int) -> None:
        """Show the next (1) or previous (-1) view, wrapping around."""
        active = self.query_one(TabbedContent).active or VIEWS[0]
        self.action_show_tab(VIEWS[(VIEWS.index(active) + step) % len(VIEWS)])

    def action_pin(self) -> None:
        """Pin the selected packages, or the highlighted one; on Pins, change pins."""
        if self._on_pins():
            chosen = self._pin_targets()
            if not chosen:
                self.notify("No pins to change.", severity="warning")
                return
            packages = [self._pin_package(pin) for pin in chosen]
            first = chosen[0]
            self.app.push_screen(
                PinDialog(
                    [p.name for p in packages],
                    current=first.kind,
                    version=first.version if first.kind is PinKind.GATING else "",
                ),
                lambda choice: self._pin_chosen(packages, choice),
            )
            return
        tab = self._tab()
        if tab is Tab.SEARCH:
            self.notify("Pin installed packages from Updates or Installed.", severity="warning")
            return
        packages = self._targets(tab)
        if not packages:
            self.notify("Highlight or select packages to pin.", severity="warning")
            return
        self.app.push_screen(
            PinDialog([p.name for p in packages]),
            lambda choice: self._pin_chosen(packages, choice),
        )

    def action_unpin(self) -> None:
        """Remove the pins of the selected packages, or of the highlighted one."""
        if self._on_pins():
            chosen = self._pin_targets()
        elif self._tab() is Tab.SEARCH:
            chosen = []
        else:
            known = {pin.package_id: pin for pin in self.pins}
            chosen = [
                known.get(p.id, Pin(p.id, PinKind.PINNING, p.source))
                for p in self._targets(self._tab())
                if p.pinned or p.id in known
            ]
        if not chosen:
            self.notify("Nothing to unpin: no pinned package is selected.", severity="warning")
            return
        names = [self._pin_package(pin).name for pin in chosen]
        self.app.push_screen(ConfirmUnpin(names), lambda yes: self._unpin_confirmed(chosen, yes))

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
    def _row_selected(self, event: DataTable.RowSelected) -> None:
        """Enter on a row opens Review; on Pins it changes the pin."""
        if event.data_table.id == "table-pins":
            self.action_pin()
        else:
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
            self.state[tab].start_loading()
            self._table(tab).loading = True
            self._render_empty(tab)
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
        try:
            pins, pin_error = self.wingbay.service.pins(), None
        except PinError as err:
            pins, pin_error = [], str(err)
        self.app.call_from_thread(self._loaded, packages, broker)
        self.app.call_from_thread(self._pins_loaded, pins, pin_error)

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

    def _change_pins(self, change: str, run: Callable[[], list[PinOutcome]]) -> None:
        try:
            outcomes = run()
        except PinError as err:
            self.app.call_from_thread(self._error, str(err))
            return
        self.app.call_from_thread(self._pins_changed, change, outcomes)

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

    def _pins_loaded(self, pins: list[Pin], error: str | None) -> None:
        self.pins = pins
        self._pin_error = error
        self._pins_load = Load.LOADED if error is None else Load.FAILED
        keys = {self.pin_key(pin) for pin in pins}
        self.pin_selection &= keys
        self._render_pins()

    def _pin_chosen(self, packages: list[Package], choice: PinChoice | None) -> None:
        if choice is None:
            return
        count = len(packages)
        self._show_status(f"Pinning {count} package{'s' if count != 1 else ''}…")
        self.run_worker(
            lambda: self._change_pins(
                "Pinned", lambda: self.wingbay.service.pin(packages, choice.kind, choice.version)
            ),
            thread=True,
            exclusive=True,
            group="pins",
        )

    def _unpin_confirmed(self, pins: list[Pin], confirmed: bool | None) -> None:  # noqa: FBT001
        if confirmed is not True:
            return
        self._show_status(f"Removing {len(pins)} pin{'s' if len(pins) != 1 else ''}…")
        self.run_worker(
            lambda: self._change_pins("Unpinned", lambda: self.wingbay.service.unpin(pins)),
            thread=True,
            exclusive=True,
            group="pins",
        )

    def _pins_changed(self, change: str, outcomes: list[PinOutcome]) -> None:
        done = [o for o in outcomes if o.ok]
        failed = [o for o in outcomes if not o.ok]
        message = f"{change} {len(done)}"
        if failed:
            details = "; ".join(f"{o.package_id}: {o.message}" for o in failed[:3])
            message += f" · {len(failed)} failed: {details}"
        severity = "error" if failed else "information"
        self.notify(DisplayText.clean(message, limit=300), severity=severity)
        self.pin_selection.clear()
        self.action_refresh()

    def _load_failed(self, message: str) -> None:
        self._loading = False
        error = f"Cannot read packages: {DisplayText.clean(message, limit=300)}"
        for tab in (Tab.UPDATES, Tab.INSTALLED):
            self.state[tab].failed(f"{error}. Press F5 to try again.")
            self._table(tab).loading = False
            self._render_empty(tab)
        if self._pins_load is not Load.LOADED:
            self._pins_loaded([], "the package list did not load")
        self._error(error)
        self._show_status("Press F5 to try again.")

    def _searched(self, packages: list[Package]) -> None:
        self.state[Tab.SEARCH].replace(packages)
        self._table(Tab.SEARCH).loading = False
        self._render_tab(Tab.SEARCH, rebuild=True)
        self._show_status()
        self._load_privileges(Tab.SEARCH)

    def _search_failed(self, message: str) -> None:
        error = f"Search failed: {DisplayText.clean(message, limit=300)}"
        self.state[Tab.SEARCH].failed(error)
        self._table(Tab.SEARCH).loading = False
        self._render_empty(Tab.SEARCH)
        self._error(error)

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
        self._render_empty(tab)
        self._show_status()

    def _empty_text(self, tab: Tab) -> str:
        """What a tab says with no rows: loading, its error, no match, or empty."""
        state = self.state[tab]
        if state.load is Load.FAILED:
            return state.error
        if state.load is Load.LOADING or (state.load is Load.IDLE and tab is not Tab.SEARCH):
            return LOADING[tab]
        if state.query and tab is not Tab.SEARCH:
            return f"No packages match “{DisplayText.clean(state.query, limit=40)}”."
        return EMPTY[tab]

    def _render_empty(self, tab: Tab) -> None:
        """Show the tab's empty text when it shows no rows."""
        empty = self.query_one(f"#empty-{tab.value}", Static)
        empty.update(self._empty_text(tab))
        empty.display = self._table(tab).row_count == 0

    def _render_pins(self) -> None:
        """Show the pins, with names and versions from the installed list."""
        table = self._pin_table()
        current = self._highlighted_pin()
        table.clear()
        for pin in self.pins:
            key = self.pin_key(pin)
            package = self._pin_package(pin)
            table.add_row(
                "■" if key in self.pin_selection else " ",
                DisplayText.cell(package.name),
                DisplayText.cell(pin.package_id),
                DisplayText.cell(package.installed_version),
                DisplayText.cell(pin.source) or "local",
                pin.kind.label,
                DisplayText.cell(pin.version),
                key=key,
            )
        if current is not None and self.pin_key(current) in {self.pin_key(p) for p in self.pins}:
            table.move_cursor(row=table.get_row_index(self.pin_key(current)))
        empty = self.query_one("#empty-pins", Static)
        if self._pin_error is not None:
            empty.update(f"Pins are unavailable: {self._pin_error}")
        else:
            empty.update(LOADING_PINS if self._pins_load is Load.LOADING else NO_PINS)
        empty.display = not self.pins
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
        if message is None and self._on_pins():
            message = labels.PINS_STATUS.format(
                pins=labels.counted(len(self.pins), "Pin"), selected=len(self.pin_selection)
            )
        if message is None:
            tab = self._tab()
            highlighted = self._highlighted(tab)
            hint = HINTS.get(self.state[tab].status(highlighted)) if highlighted else None
            shown = labels.SHOWN.format(count=len(self.state[tab].visible()))
            message = hint or f"{self.state.summary()}  ·  {shown}  ·  {BROKER[self._broker]}"
        self.query_one("#status", Static).update(message)

    # Lookups

    def _tab(self) -> Tab:
        """The package tab on screen; Updates while Pins is on screen."""
        active = self.query_one(TabbedContent).active
        return Tab(active) if active and active != PINS else Tab.UPDATES

    def _on_pins(self) -> bool:
        return self.query_one(TabbedContent).active == PINS

    def _view_table(self) -> DataTable[str]:
        return self._pin_table() if self._on_pins() else self._table(self._tab())

    def _pin_table(self) -> DataTable[str]:
        return self.query_one("#table-pins", DataTable)

    @staticmethod
    def pin_key(pin: Pin) -> str:
        """A row key that is unique per pin: WinGet keys pins by id and source."""
        return f"{pin.source or ''}/{pin.package_id}"

    def _highlighted_pin(self) -> Pin | None:
        table = self._pin_table()
        if table.row_count == 0:
            return None
        try:
            key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        except Exception:  # noqa: BLE001 - an empty or stale cursor means no row
            return None
        return next((p for p in self.pins if self.pin_key(p) == key), None)

    def _pin_targets(self) -> list[Pin]:
        """Selected pins, or the highlighted one when none are selected."""
        chosen = [p for p in self.pins if self.pin_key(p) in self.pin_selection]
        if chosen:
            return chosen
        highlighted = self._highlighted_pin()
        return [highlighted] if highlighted is not None else []

    def _pin_package(self, pin: Pin) -> Package:
        """The installed package a pin belongs to, or a stand-in named by its id."""
        for package in self.state[Tab.INSTALLED].packages:
            if package.id == pin.package_id and (pin.source in {None, package.source}):
                return package
        return Package(pin.package_id, pin.package_id, source=pin.source)

    def _targets(self, tab: Tab) -> list[Package]:
        """Selected packages on ``tab``, or the highlighted one when none are."""
        state = self.state[tab]
        chosen = state.selection.ordered(state.packages)
        if chosen:
            return chosen
        highlighted = self._highlighted(tab)
        return [highlighted] if highlighted is not None else []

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
