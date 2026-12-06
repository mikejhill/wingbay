"""Help: every key for the screen it was opened from."""

from __future__ import annotations

from typing import ClassVar, Final, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static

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
        ("1 / 2 / 3", "Updates, Installed, Search"),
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
GLOBAL: Final = [
    ("?", "this help"),
    ("T", "switch light and dark theme"),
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
        with Vertical(id="help-dialog"):
            yield Static("Keys", id="help-title")
            table: DataTable[str] = DataTable(id="help-keys", cursor_type="none", show_header=False)
            yield table
            yield Static("Escape closes this help.", id="help-hint")

    def on_mount(self) -> None:
        """Fill the table."""
        table = self.query_one("#help-keys", DataTable)
        table.add_columns("Key", "Does")
        for key, does in [*KEYS.get(self.screen_name, []), *GLOBAL]:
            table.add_row(key, does)

    def action_close(self) -> None:
        """Close the help."""
        self.dismiss(None)
