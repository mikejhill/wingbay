"""Help: every key for the screen it was opened from."""

from __future__ import annotations

from typing import ClassVar, Final, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

from wingbay import labels, messages
from wingbay.pins import PinKind

KEYS: Final[dict[str, list[tuple[str, str]]]] = {
    "MainScreen": [
        ("x", "Select or deselect the highlighted package"),
        ("a / n", "Select all or none; a skips pinned and unknown versions"),
        ("A", "Select all, pinned and unknown versions too"),
        ("u", "Queue an upgrade for the selection or highlighted row"),
        ("i", "Queue an install (available packages)"),
        ("r", "Queue an uninstall (installed packages; Review asks first)"),
        ("p", "Pin, or unpin pinned rows, for the selection or highlighted row"),
        ("P", "Pin options: pick or change the kind of pin, or unpin"),
        ("z", "Dequeue everything for the selection or row"),
        ("Same key again", "Dequeue that step when every selected row has it"),
        ("Enter", "Review the queue, then run it"),
        ("1 / 2 / 3 / 4 / 5", "Type: Installed, Upgrades, Pinned, Available, All"),
        (",", "Settings: preferences, accepted warnings, the broker, and files"),
        ("Left / Right", "Previous or next type"),
        ("Tab / Shift+Tab", "Next or previous type, from the filter too"),
        ("d", "Details: description, publisher, license, and release notes"),
        ("/", "Filter by name or ID; Available and All also search the sources"),
        ("Up / Down", "Move one row, from the filter too; j and k also move"),
        ("g / G", "Top or bottom of the list"),
        ("Escape", "Leave the filter box; on the list, clear the filter"),
        ("c", "Copy the highlighted row's WinGet command"),
        ("h", "History of every change Wingbay made"),
        ("R", "Refresh the package list"),
    ],
    "ReviewScreen": [
        ("Enter", "Run every step in order"),
        ("u / a", "Run the highlighted step as user or as admin"),
        ("d", "Back to the route Wingbay picked"),
        ("c", "Copy the highlighted step's WinGet command"),
        ("Escape / q", "Back to the list; the queue is kept"),
    ],
    "RunScreen": [
        ("c", "Stop after the current item; installers are never killed"),
        ("s", "Skip a step that waits for another installation to finish"),
        ("Ctrl+C", "End the current WinGet command and skip the rest"),
        ("l", "Show or hide the log"),
        ("m", "Maximize or restore the log; Escape also restores it"),
        ("o", "Show this run's log file in its folder"),
        ("p", "Copy the log file's path, to follow it in another program"),
        ("End", "In the log (Tab moves to it): follow new lines again"),
    ],
    "SummaryScreen": [
        ("Enter", "Show the highlighted item's full log"),
        ("c", "Copy the highlighted item's WinGet command"),
        ("o", "Show this run's log in its folder"),
        ("r", "Retry the failed items"),
        ("Escape / q", "Back to the list"),
    ],
    "LogScreen": [
        ("c", "Copy this item's WinGet command"),
        ("o", "Show this run's log in its folder"),
        ("Escape / Enter / q", "Back"),
    ],
    "HistoryScreen": [
        ("Enter", "Show the highlighted entry's log"),
        ("/", "Filter by package, action, or result"),
        ("Escape", "Clear the filter, then back to the list"),
        ("q", "Back to the list at once"),
    ],
    "SettingsScreen": [
        ("Enter", "Next value, or the highlighted row's action (it asks first)"),
        ("Left / Right", "Previous or next value"),
        ("c", "Copy the highlighted file's path"),
        ("Escape / q", "Back to the list"),
    ],
}
# What each Type filter lists, under the keys on the main screen's help.
TYPES: Final = [
    ("Installed", "Every installed package"),
    ("Upgrades", "Installed packages with a newer version"),
    ("Pinned", "Every pin"),
    ("Available", "Packages you do not have that match the filter text"),
    ("All", "Installed and available packages that match the filter text"),
]
LEGEND: Final[dict[str, list[tuple[str, str]]]] = {
    "MainScreen": [
        ("■", "Selected"),
        ("Upgrade Available", "State: installed, and a newer version is available"),
        ("Installed", "State: installed and up to date"),
        ("Pinned", "State: pinned in WinGet; a skips it; Available shows any update"),
        ("Unknown Version", "State: WinGet cannot read the installed version; a skips it"),
        ("Available", "State: not installed; found by the text filter's search"),
        ("Pin Only", "State: pinned in WinGet but not installed; unpin it"),
        ("Queue", "Changes queued for the row, in run order, such as Unpin, Upgrade"),
        ("Admin", "The row's main action needs administrator rights"),
        ("User", "The row's main action runs without administrator rights"),
        ("May Prompt", "No elevation data; the installer may show its own UAC prompt"),
        ("Unknown", "WinGet gave no installer details for this package"),
        ("…", "Still reading installer details or the version"),
    ],
}
# Shown on the main screen's help, under the columns.
PIN_KINDS: Final = [(kind.label, kind.meaning) for kind in PinKind]
RUN_ORDER_NOTE: Final = "Queued steps run as unpins, uninstalls, installs, upgrades, then pins."
GLOBAL: Final = [
    ("?", "This help"),
    ("t", "Switch theme: dark, light, black; Wingbay remembers it"),
    ("Escape", "Close a problem popup first; then its usual job"),
    ("Ctrl+C twice", "Quit from anywhere, even during a run"),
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
                yield Static(labels.HELP_TYPES, id="help-types-title")
                types: DataTable[str] = DataTable(
                    id="help-types", cursor_type="none", show_header=False
                )
                types.can_focus = False
                yield types
                yield Static(labels.HELP_COLUMNS, id="help-legend-title")
                legend: DataTable[str] = DataTable(
                    id="help-legend", cursor_type="none", show_header=False
                )
                legend.can_focus = False
                yield legend
                yield Static(labels.HELP_PINS, id="help-pins-title")
                kinds: DataTable[str] = DataTable(
                    id="help-pins", cursor_type="none", show_header=False
                )
                kinds.can_focus = False
                yield kinds
                yield Static(RUN_ORDER_NOTE, id="help-order")
                yield Static(labels.HELP_ABOUT, id="help-about-title")
                about = "\n".join([messages.NAME_ORIGIN, *messages.NOTICE_LINES])
                yield Static(about, id="help-about", markup=False)
            yield Static("Up and Down scroll; Escape or q closes this help.", id="help-hint")

    def on_mount(self) -> None:
        """Fill the table."""
        table = self.query_one("#help-keys", DataTable)
        table.add_columns("Key", "Does")
        for key, does in [*KEYS.get(self.screen_name, []), *GLOBAL]:
            table.add_row(key, does)
        if self.screen_name in LEGEND:
            types = self.query_one("#help-types", DataTable)
            types.add_columns("Type", "Lists")
            for kind, lists in TYPES:
                types.add_row(kind, lists)
            legend = self.query_one("#help-legend", DataTable)
            legend.add_columns("Text", "Means")
            for text, means in LEGEND[self.screen_name]:
                legend.add_row(text, means)
            kinds = self.query_one("#help-pins", DataTable)
            kinds.add_columns("Kind", "Means")
            for kind, means in PIN_KINDS:
                kinds.add_row(kind, means)

    def action_close(self) -> None:
        """Close the help."""
        self.dismiss(None)
