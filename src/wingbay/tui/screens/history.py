"""History: every change Wingbay made, newest first, with each step's log (ADR-0019)."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Final, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import Footer, Input, RichLog, Static

from wingbay.history import COLUMNS, HistoryEntry
from wingbay.shared import DisplayText
from wingbay.tui.desktop import desktop_of
from wingbay.tui.screens.log import LogScreen
from wingbay.tui.widgets import FitTable, TitleBar, say

EMPTY: Final = "No history yet. Every change Wingbay makes is listed here."
NO_MATCH: Final = "Nothing in the history matches."
LOG_GONE: Final = (
    "This log is no longer kept; Run Logs Kept in Settings (,) sets how many runs keep theirs."
)


class HistoryScreen(Screen[None]):
    """List history entries; filter them, and open an entry's log."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "show_log", "Log"),
        Binding("slash", "focus_filter", "Filter"),
        Binding("o", "open_folder", "Log Folder"),
        Binding("escape", "back", "Back"),
        # Unlike Escape, q never clears the filter: it only leaves the page (ADR-0039).
        Binding("q", "close", "Close", show=False),
    ]

    def __init__(self, entries: list[HistoryEntry]) -> None:
        super().__init__()
        self.entries = entries
        self.shown: list[HistoryEntry] = list(entries)

    @override
    def compose(self) -> ComposeResult:
        """Lay out the filter, the table, and the highlighted entry's detail."""
        yield TitleBar()
        yield Input(placeholder="Filter by package, action, or result (/)", id="history-filter")
        yield FitTable(id="history-items", flex={"package": 2, "result": 2})
        yield Static("", id="history-detail", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        """Fill the table and focus it."""
        table = self.query_one("#history-items", FitTable)
        for label in COLUMNS:
            table.add_column(label, key=label.lower())
        self._fill()
        table.focus()

    def _fill(self) -> None:
        table = self.query_one("#history-items", FitTable)
        table.clear()
        for index, entry in enumerate(self.shown):
            table.add_row(*entry.cells(), key=str(index))
        if not self.shown:
            self._detail(None)

    @on(Input.Changed, "#history-filter")
    def _filtered(self, event: Input.Changed) -> None:
        self.shown = [entry for entry in self.entries if entry.matches(event.value)]
        self._fill()

    @on(Input.Submitted, "#history-filter")
    def _submitted(self, _event: Input.Submitted) -> None:
        self.query_one("#history-items", FitTable).focus()

    @on(FitTable.RowSelected)
    def _selected(self, _event: FitTable.RowSelected) -> None:
        self.action_show_log()

    @on(FitTable.RowHighlighted)
    def _highlighted(self, event: FitTable.RowHighlighted) -> None:
        self._detail(self._entry(event.cursor_row))

    def _detail(self, entry: HistoryEntry | None) -> None:
        detail = self.query_one("#history-detail", Static)
        if entry is None:
            detail.update(EMPTY if not self.entries else NO_MATCH)
            return
        lines = [f"{entry.name} ({entry.package_id}): {entry.action}, {entry.status}"]
        if entry.message:
            lines.append(DisplayText.clean(entry.message, limit=300))
        if entry.log is not None:
            lines.append(f"Log (Enter opens it): {entry.log}")
        detail.update("\n".join(lines))

    def _entry(self, row: int) -> HistoryEntry | None:
        return self.shown[row] if 0 <= row < len(self.shown) else None

    def _current(self) -> HistoryEntry | None:
        return self._entry(self.query_one("#history-items", FitTable).cursor_row)

    def action_focus_filter(self) -> None:
        """Move focus to the filter."""
        self.query_one("#history-filter", Input).focus()

    def action_show_log(self) -> None:
        """Open the highlighted entry's log."""
        entry = self._current()
        if entry is None:
            return
        lines = self._log_lines(entry)
        if lines is None:
            say(self.app, LOG_GONE, warning=True)
            return
        self.app.push_screen(HistoryLogScreen(entry, lines))

    @staticmethod
    def _log_lines(entry: HistoryEntry) -> list[str] | None:
        """The entry's log lines; entries without a step number have a log of their own."""
        if entry.log is None:
            return None
        if entry.seq is None:
            return LogScreen.read(entry.log)
        return LogScreen.item_lines(entry.log, entry.seq)

    def action_open_folder(self) -> None:
        """Open the highlighted entry's run folder."""
        entry = self._current()
        folder = entry.run_folder if entry is not None else None
        if (
            folder is None
            or not Path(folder).is_dir()
            or not desktop_of(self.app).open_folder(folder)
        ):
            say(self.app, LOG_GONE, warning=True)

    def action_back(self) -> None:
        """Clear the filter first, then go back to the list."""
        box = self.query_one("#history-filter", Input)
        if box.value:
            box.value = ""
            self.query_one("#history-items", FitTable).focus()
            return
        self.action_close()

    def action_close(self) -> None:
        """Go back to the list, whatever the filter says."""
        self.dismiss(None)


class HistoryLogScreen(Screen[None]):
    """One history entry's log."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape,enter,q", "back", "Back")]

    def __init__(self, entry: HistoryEntry, lines: list[str]) -> None:
        super().__init__()
        self.entry = entry
        self.lines = lines

    @override
    def compose(self) -> ComposeResult:
        """Lay out the title and the log."""
        yield TitleBar()
        yield Static(
            f"{self.entry.action.capitalize()} {DisplayText.cell(self.entry.name)} "
            f"({self.entry.package_id})",
            id="log-title",
            markup=False,
        )
        yield RichLog(id="log-text", wrap=True, markup=False, max_lines=20_000)
        yield Footer()

    def on_mount(self) -> None:
        """Fill in the log."""
        text = self.query_one("#log-text", RichLog)
        for line in self.lines:
            text.write(line)
        text.focus()

    def action_back(self) -> None:
        """Back to the history."""
        self.dismiss(None)
