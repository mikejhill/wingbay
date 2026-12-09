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
        ("Space", "select or deselect the highlighted package"),
        (
            "A / N / I",
            "select all, none, or invert (pinned and unknown versions stay out)",
        ),
        ("Enter", "review the selection: nothing runs before Review"),
        ("/", "filter this tab; on Search, type and press Enter"),
        ("Escape", "leave the filter box"),
        ("1 / 2 / 3 / 4", "Updates, Installed, Search, Pins"),
        ("Tab / Shift+Tab", "next or previous view"),
        ("p", "pin the selected packages, or the highlighted one"),
        ("P", "unpin them; on Pins, p or Enter changes a pin"),
        ("C", "copy the highlighted package's winget command"),
        ("F5", "refresh the package list"),
    ],
    "ReviewScreen": [
        ("Enter", "run the plan (uninstalls ask first)"),
        ("D", "move an admin item to the user route, or back"),
        ("U / A", "choose user or admin for items without elevation data"),
        ("C", "copy the highlighted item's winget command"),
        ("Escape", "back to the lists; nothing ran"),
    ],
    "RunScreen": [
        ("C", "stop after the current item; installers are never killed"),
        ("L", "show or hide the log"),
    ],
    "SummaryScreen": [
        ("Enter", "show the highlighted item's full log and WinGet's log"),
        ("C", "copy the highlighted item's winget command"),
        ("O", "open this run's log folder"),
        ("R", "retry the failed items"),
        ("Escape", "back to the lists"),
    ],
    "LogScreen": [
        ("C", "copy this item's winget command"),
        ("O", "open this run's log folder"),
        ("Escape / Enter", "back to the summary"),
    ],
}
LEGEND: Final[dict[str, list[tuple[str, str]]]] = {
    "MainScreen": [
        ("■", "selected"),
        ("Admin", "needs administrator rights: runs through the broker or one UAC prompt"),
        ("User", "runs without administrator rights"),
        ("May prompt", "no elevation data; the installer may show its own UAC prompt"),
        ("Unknown", "WinGet gave no installer details for this package"),
        ("…", "still reading installer details"),
        ("pinned", "pinned in WinGet; A and I skip it, Space selects it unless a pin blocks it"),
        ("unknown ver", "WinGet cannot read the installed version; A and I skip it"),
        ("Pinning", "pin: left out of 'upgrade all'; an explicit upgrade still works"),
        ("Blocking", "pin: never upgraded, not even explicitly, until unpinned"),
        ("Gating", "pin: upgraded only within the version range shown"),
    ],
}
GLOBAL: Final = [
    ("?", "this help"),
    ("T", "switch theme: dark, light, black"),
    ("Q", "quit"),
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
