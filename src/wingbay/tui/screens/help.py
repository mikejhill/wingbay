"""Help: every key for the screen it was opened from."""

from __future__ import annotations

from typing import ClassVar, Final, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from wingbay import labels

KEYS: Final[dict[str, list[tuple[str, str]]]] = {
    "MainScreen": [
        ("Space", "Select or deselect the highlighted package"),
        ("A / N / I", "Select all, none, or invert; pinned and unknown versions stay out"),
        ("Enter", "Upgrade or install each selected row, as its state allows"),
        ("U", "Upgrade the selection; Review names the rows it skips"),
        ("+ / Insert", "Install the selection (rows that are not installed)"),
        ("- / Delete", "Uninstall the selection (installed rows; asks first)"),
        ("p", "Pin the selection, or change its pins"),
        ("P", "Unpin the selection"),
        ("1 / 2 / 3 / 4 / 5", "Type: All, Upgrades, Installed, Pinned, Not Installed"),
        ("Tab / Shift+Tab", "Next or previous type"),
        ("/", "Filter by name or ID; a pause or Enter also searches the sources"),
        ("Up / Down", "From the filter, move into the grid one row"),
        ("Escape", "Leave the filter box"),
        ("C", "Copy the highlighted row's WinGet command"),
        ("F5", "Refresh the package list"),
    ],
    "ReviewScreen": [
        ("Enter", "Run the plan (uninstalls ask first)"),
        ("D", "Move an admin item to the user route, or back"),
        ("U / A", "Choose user or admin for items without elevation data"),
        ("C", "Copy the highlighted item's WinGet command"),
        ("Escape", "Back to the grid; nothing ran"),
    ],
    "RunScreen": [
        ("C", "Stop after the current item; installers are never killed"),
        ("L", "Show or hide the log"),
    ],
    "SummaryScreen": [
        ("Enter", "Show the highlighted item's full log and WinGet's log"),
        ("C", "Copy the highlighted item's WinGet command"),
        ("O", "Open this run's log folder"),
        ("R", "Retry the failed items"),
        ("Escape", "Back to the grid"),
    ],
    "LogScreen": [
        ("C", "Copy this item's WinGet command"),
        ("O", "Open this run's log folder"),
        ("Escape / Enter", "Back to the summary"),
    ],
}
LEGEND: Final[dict[str, list[tuple[str, str]]]] = {
    "MainScreen": [
        ("■", "Selected"),
        ("Upgrade Available", "State: installed, and a newer version is available"),
        ("Installed", "State: installed and up to date"),
        ("Pinned", "State: pinned in WinGet; A and I skip it; Available shows any update"),
        ("Unknown Version", "State: WinGet cannot read the installed version; A and I skip it"),
        ("Not Installed", "State: found in the sources by the text filter's search"),
        ("Admin", "The row's main action needs administrator rights"),
        ("User", "The row's main action runs without administrator rights"),
        ("May Prompt", "No elevation data; the installer may show its own UAC prompt"),
        ("Unknown", "WinGet gave no installer details for this package"),
        ("…", "Still reading installer details"),
        ("Pinning", "Pin: left out of 'upgrade all'; an explicit upgrade still works"),
        ("Blocking", "Pin: never upgraded, not even explicitly, until unpinned"),
        ("Gating", "Pin: upgraded only within the version range"),
    ],
}
GLOBAL: Final = [
    ("?", "This help"),
    ("T", "Switch theme: dark, light, black"),
    ("Q", "Quit"),
]


class HelpScreen(ModalScreen[None]):
    """List the keys for one screen plus the global keys."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape,question_mark,enter,q", "close", "Close"),
    ]

    def __init__(self, screen_name: str) -> None:
        super().__init__()
        self.screen_name = screen_name

    @override
    def compose(self) -> ComposeResult:
        """Lay out the key table."""
        with VerticalScroll(id="help-dialog"):
            yield Static(labels.HELP_KEYS, id="help-title")
            table: DataTable[str] = DataTable(id="help-keys", cursor_type="none", show_header=False)
            # The dialog scrolls, not the tables, so arrow keys reach it.
            table.can_focus = False
            yield table
            if self.screen_name in LEGEND:
                yield Static(labels.HELP_COLUMNS, id="help-legend-title")
                legend: DataTable[str] = DataTable(
                    id="help-legend", cursor_type="none", show_header=False
                )
                legend.can_focus = False
                yield legend
            yield Static("Up and Down scroll; Escape closes this help.", id="help-hint")

    def on_mount(self) -> None:
        """Fill the table."""
        table = self.query_one("#help-keys", DataTable)
        table.add_columns("Key", "Does")
        for key, does in [*KEYS.get(self.screen_name, []), *GLOBAL]:
            table.add_row(key, does)
        if self.screen_name in LEGEND:
            legend = self.query_one("#help-legend", DataTable)
            legend.add_columns("Text", "Means")
            for text, means in LEGEND[self.screen_name]:
                legend.add_row(text, means)

    def action_close(self) -> None:
        """Close the help."""
        self.dismiss(None)
