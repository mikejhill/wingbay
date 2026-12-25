"""Settings: preferences, the warnings already accepted, the broker, and Wingbay's files."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Final, cast, override

from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Footer, Static

from wingbay import labels, messages
from wingbay.config import DEFAULT_LOGS_KEEP, DEFAULT_THEME, DEFAULT_TYPE, Settings
from wingbay.core.ports import BrokerAdmin, BrokerState
from wingbay.core.router import UnknownRoutePolicy
from wingbay.core.service import INSTALLER_NOTICE
from wingbay.exceptions import AppError
from wingbay.models import DisplayText
from wingbay.tui.desktop import desktop_of
from wingbay.tui.model import TypeFilter
from wingbay.tui.widgets import FitTable, TitleBar, say

if TYPE_CHECKING:
    from wingbay.tui.app import WingbayApp

# The choices of each setting: its saved value and what the page shows.
THEMES: Final = (("dark", "Dark"), ("light", "Light"), ("black", "Black"))
TYPES: Final = tuple((kind.value, kind.label) for kind in TypeFilter)
ROUTES: Final = (("user", "User"), ("admin", "Admin"), ("ask", "Ask"))
HISTORY_KEEP: Final = ((0, "All"), (100, "100"), (500, "500"), (1000, "1,000"), (5000, "5,000"))
LOGS_KEEP: Final = ((10, "10"), (30, "30"), (100, "100"), (300, "300"))
BROKER_STATUS: Final = {
    BrokerState.READY: "Ready",
    BrokerState.NOT_INSTALLED: "Not Installed",
    BrokerState.HASH_MISMATCH: "Outdated",
    BrokerState.UNSUPPORTED: "Unavailable",
}
NOW: Final = "Applies now."
NEXT_START: Final = "Applies the next time Wingbay starts."


@dataclass(slots=True)
class Preferences:
    """The settings the Settings page shows and changes, as they are now."""

    theme: str = DEFAULT_THEME
    default_type: str = DEFAULT_TYPE
    unknown_route: str = UnknownRoutePolicy.USER.value
    history_keep: int = 0
    logs_keep: int = DEFAULT_LOGS_KEEP
    sources: tuple[str, ...] = ("winget",)
    # Wingbay's files and folders, by what they are.
    files: tuple[tuple[str, Path], ...] = field(default_factory=tuple[tuple[str, Path], ...])

    @classmethod
    def of(cls, settings: Settings, files: tuple[tuple[str, Path], ...] = ()) -> Preferences:
        """The preferences ``settings`` loaded."""
        return cls(
            theme=settings.theme,
            default_type=settings.default_type,
            unknown_route=settings.unknown_route.value,
            history_keep=settings.history_keep,
            logs_keep=settings.logs_keep,
            sources=settings.broker_sources,
            files=files,
        )


class RowKind(StrEnum):
    """What Enter does on a row."""

    CHOICE = "choice"
    ACTION = "action"
    INFO = "info"
    FILE = "file"


@dataclass(frozen=True, slots=True)
class Choice:
    """A setting with a few values: its table and key in the file, and its values."""

    table: str
    key: str
    attribute: str
    values: tuple[tuple[str | int, str], ...]
    applies: str

    def shown(self, value: str | int) -> str:
        """The page's name for ``value``."""
        return next((name for saved, name in self.values if saved == value), str(value))

    def after(self, value: str | int, step: int) -> str | int:
        """The value ``step`` places after ``value``, wrapping around."""
        saved = [v for v, _ in self.values]
        index = saved.index(value) if value in saved else -1
        return saved[(index + step) % len(saved)]


CHOICES: Final = {
    "theme": Choice("ui", "theme", "theme", THEMES, NOW),
    "start": Choice("ui", "default_type", "default_type", TYPES, NEXT_START),
    "route": Choice("routing", "unknown", "unknown_route", ROUTES, "Applies from the next Review."),
    "history": Choice("history", "keep", "history_keep", HISTORY_KEEP, NEXT_START),
    "logs": Choice("logs", "keep", "logs_keep", LOGS_KEEP, NEXT_START),
}
NOTES: Final = {
    "theme": "The colors of every screen. t on any screen also switches it.",
    "start": "The type the package list starts on. s on the grid sets it to the type shown.",
    "route": (
        "Where a step goes when its installer does not say whether it needs administrator "
        "rights: User runs it as you (the installer may still ask), Admin runs it elevated, "
        "and Ask marks it on Review so you pick. Review can change any step's route."
    ),
    "history": "How many entries History keeps, newest first; older ones are deleted.",
    "logs": "How many runs keep their log folders, newest first; older folders are deleted.",
    "accepted": (
        "Warnings you accepted are not shown again. Enter forgets them, so each one "
        "shows again the next time it applies."
    ),
    "broker": messages.BROKER_ABOUT,
    "sources": messages.BROKER_SOURCES,
    "file": "Enter opens the folder that holds it; c copies the path.",
}


@dataclass(frozen=True, slots=True)
class Row:
    """One line of the Settings page."""

    key: str
    kind: RowKind
    label: str
    value: str
    note: str


class SettingsScreen(Screen[None]):
    """Show every setting; Enter or Right changes the highlighted one, Left goes back one."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter,space", "change(1)", "Change", key_display="⏎"),
        Binding("right", "change(1)", "Next Value", show=False),
        Binding("left", "change(-1)", "Previous Value", show=False),
        Binding("c", "copy_path", "Copy Path", show=False),
        Binding("escape", "back", "Back"),
    ]

    def __init__(self, preferences: Preferences, broker: BrokerAdmin | None = None) -> None:
        super().__init__()
        self.preferences = preferences
        self.broker = broker
        self.rows: list[Row] = []

    @property
    def wingbay(self) -> WingbayApp:
        """The app, typed."""
        return cast("WingbayApp", self.app)

    @override
    def compose(self) -> ComposeResult:
        """Lay out the settings table and the highlighted row's explanation."""
        yield TitleBar()
        yield Static(labels.SETTINGS_TITLE, id="settings-title")
        yield FitTable(id="settings-items", flex={"value": 1})
        yield Static("", id="settings-note", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        """Fill the table and focus it."""
        table = self.query_one("#settings-items", FitTable)
        table.add_column(labels.SETTING, key="setting")
        table.add_column(labels.VALUE, key="value")
        self._fill()
        table.focus()

    def _broker_state(self) -> BrokerState | None:
        if self.broker is None:
            return None
        try:
            return self.broker.state()
        except (AppError, OSError):
            return BrokerState.UNSUPPORTED

    def build(self) -> list[Row]:
        """Every row, from the current preferences and broker state."""
        prefs = self.preferences
        rows = [
            self._choice("theme", labels.SETTING_THEME, prefs.theme),
            self._choice("start", labels.SETTING_START, prefs.default_type),
            self._choice("route", labels.SETTING_ROUTE, prefs.unknown_route),
            self._choice("history", labels.SETTING_HISTORY, prefs.history_keep),
            self._choice("logs", labels.SETTING_LOGS, prefs.logs_keep),
        ]
        shown = {INSTALLER_NOTICE: labels.INSTALLER_NOTICE}
        accepted = sorted(shown.get(name, name) for name in self.wingbay.service.acknowledged())
        rows.append(
            Row(
                "accepted",
                RowKind.ACTION if accepted else RowKind.INFO,
                labels.SETTING_ACCEPTED,
                ", ".join(accepted) or labels.NONE,
                NOTES["accepted"] if accepted else "No warning has been accepted.",
            )
        )
        rows.extend(self._broker_rows())
        rows.extend(
            Row(f"file:{index}", RowKind.FILE, self.titled(name), str(path), NOTES["file"])
            for index, (name, path) in enumerate(prefs.files)
        )
        return rows

    @staticmethod
    def titled(name: str) -> str:
        """``name`` in Title Case, keeping words already capitalized (``WinGet``)."""
        small = {"a", "an", "and", "for", "in", "of", "or", "the", "to"}
        words = name.split(" ")
        return " ".join(
            word if (word in small and 0 < index < len(words) - 1) else word[:1].upper() + word[1:]
            for index, word in enumerate(words)
        ).replace("(o", "(O")

    def _choice(self, key: str, label: str, value: str | int) -> Row:
        choice = CHOICES[key]
        return Row(
            key, RowKind.CHOICE, label, choice.shown(value), f"{NOTES[key]} {choice.applies}"
        )

    def _broker_rows(self) -> list[Row]:
        state = self._broker_state()
        status = BROKER_STATUS[state or BrokerState.UNSUPPORTED]
        rows = [Row("broker", RowKind.INFO, labels.SETTING_BROKER, status, NOTES["broker"])]
        sources = ", ".join(self.preferences.sources)
        rows.append(Row("sources", RowKind.INFO, labels.SETTING_SOURCES, sources, NOTES["sources"]))
        if state in {BrokerState.NOT_INSTALLED, BrokerState.HASH_MISMATCH}:
            action = (
                labels.INSTALL_BROKER
                if state is BrokerState.NOT_INSTALLED
                else labels.UPDATE_BROKER
            )
            rows.append(
                Row("broker-install", RowKind.ACTION, action, "", messages.BROKER_INSTALL_NOTE)
            )
        if state in {BrokerState.READY, BrokerState.HASH_MISMATCH}:
            rows.append(
                Row(
                    "broker-remove",
                    RowKind.ACTION,
                    labels.REMOVE_BROKER,
                    "",
                    messages.BROKER_REMOVE_NOTE,
                )
            )
        return rows

    def _fill(self, keep: str | None = None) -> None:
        table = self.query_one("#settings-items", FitTable)
        current = keep or self._current_key()
        self.rows = self.build()
        table.clear()
        for row in self.rows:
            table.add_row(row.label, row.value, key=row.key)
        keys = [row.key for row in self.rows]
        if current in keys:
            table.move_cursor(row=keys.index(current))
        self._note()

    def _current_key(self) -> str | None:
        row = self._current()
        return row.key if row is not None else None

    def _current(self) -> Row | None:
        if not self.is_mounted:
            return None
        index = self.query_one("#settings-items", FitTable).cursor_row
        return self.rows[index] if 0 <= index < len(self.rows) else None

    @on(FitTable.RowHighlighted)
    def _highlighted(self, _event: FitTable.RowHighlighted) -> None:
        self._note()

    @on(FitTable.RowSelected)
    def _selected(self, event: FitTable.RowSelected) -> None:
        """Enter on the table: the list takes the key, so act on its selection."""
        event.stop()
        self.action_change(1)

    def _note(self) -> None:
        row = self._current()
        self.query_one("#settings-note", Static).update(row.note if row is not None else "")

    def action_change(self, step: int) -> None:
        """Change the highlighted setting, or do the highlighted row's action."""
        row = self._current()
        if row is None:
            return
        if row.kind is RowKind.CHOICE:
            self._step(row.key, step)
        elif row.kind is RowKind.FILE and step > 0:
            self._open(row)
        elif row.kind is RowKind.ACTION and step > 0:
            self._act(row)

    def _step(self, key: str, step: int) -> None:
        choice = CHOICES[key]
        current = getattr(self.preferences, choice.attribute)
        value = choice.after(current, step)
        if not self.wingbay.change_setting(choice.table, choice.key, value):
            return
        setattr(self.preferences, choice.attribute, value)
        self._fill(keep=key)

    def _open(self, row: Row) -> None:
        path = Path(row.value)
        folder = path if path.is_dir() else path.parent
        if not desktop_of(self.app).open_folder(str(folder)):
            say(self.app, messages.FOLDER_MISSING.format(folder=folder), warning=True)

    def action_copy_path(self) -> None:
        """Copy the highlighted file's path."""
        row = self._current()
        if row is not None and row.kind is RowKind.FILE:
            desktop_of(self.app).copy(self.app, row.value)
            say(self.app, messages.COPIED_PATH)

    def _act(self, row: Row) -> None:
        if row.key == "accepted":
            if self.wingbay.service.reset_acknowledgements():
                say(self.app, messages.ACCEPTED_RESET)
            else:
                say(self.app, messages.ACCEPTED_NOT_RESET, warning=True)
            self._fill(keep=row.key)
        elif row.key in {"broker-install", "broker-remove"}:
            install = row.key == "broker-install"
            self.app.push_screen(
                BrokerSetupDialog(install=install),
                lambda yes: self._confirmed(yes, install=install),
            )

    def _confirmed(self, yes: bool | None, *, install: bool) -> None:  # noqa: FBT001
        if yes is True:
            say(self.app, messages.BROKER_ASKING)
            self._change_broker(install=install)

    @work(thread=True, exclusive=True, group="broker-setup")
    def _change_broker(self, *, install: bool) -> None:
        """Install or remove the broker; Windows shows one UAC prompt."""
        broker = self.broker
        if broker is None:
            return
        try:
            (broker.install if install else broker.uninstall)()
        except (AppError, OSError) as err:
            reason = DisplayText.clean(str(err), limit=300)
            self.app.call_from_thread(
                say, self.app, messages.BROKER_SETUP_FAILED.format(reason=reason), warning=True
            )
        else:
            done = messages.BROKER_INSTALLED if install else messages.BROKER_REMOVED
            self.app.call_from_thread(say, self.app, done)
        self.app.call_from_thread(self._fill, "broker")

    def action_back(self) -> None:
        """Back to the package list."""
        self.dismiss(None)


class BrokerSetupDialog(ModalScreen[bool]):
    """Explain installing or removing the broker, and ask first. Focus starts on Go Back."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "answer(False)", "Go Back"),
        Binding("y", "answer(True)", "Continue"),
    ]

    def __init__(self, *, install: bool) -> None:
        super().__init__()
        self.install = install

    @override
    def compose(self) -> ComposeResult:
        """Lay out what will happen and the two answers."""
        title = labels.INSTALL_BROKER if self.install else labels.REMOVE_BROKER
        body = messages.BROKER_INSTALL_ASK if self.install else messages.BROKER_REMOVE_ASK
        with Vertical(id="broker-dialog"):
            yield Static(title, id="broker-banner")
            yield Static(body, id="broker-reason", markup=False)
            with Horizontal(id="broker-buttons"):
                yield Button(labels.GO_BACK, id="no", variant="primary")
                yield Button(title, id="yes", variant="warning")

    def on_mount(self) -> None:
        """Start on the safe answer."""
        self.query_one("#no", Button).focus()

    def action_answer(self, answer: bool) -> None:  # noqa: FBT001 - binding argument
        """Close with ``answer``."""
        self.dismiss(answer)

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")
