"""Pin dialogs: choose a pin for packages, and confirm removing pins."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Final, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, RadioButton, RadioSet, Static

from wingbay import labels
from wingbay.core.pins import RANGE_PATTERN, PinKind
from wingbay.models import DisplayText

SHOWN_NAMES: Final = 8
KINDS: Final = tuple(PinKind)


@dataclass(frozen=True, slots=True)
class PinChoice:
    """The pin the user chose: its kind, and the range for a gating pin."""

    kind: PinKind
    version: str | None = None


class NameList:
    """The package names a dialog acts on, shortened past a few."""

    @staticmethod
    def text(names: list[str]) -> str:
        """Bullet lines for up to eight names, then a count of the rest."""
        shown = [f"  • {DisplayText.cell(name, limit=60)}" for name in names[:SHOWN_NAMES]]
        if len(names) > SHOWN_NAMES:
            shown.append(f"  … and {len(names) - SHOWN_NAMES} more")
        return "\n".join(shown)


class PinDialog(ModalScreen[PinChoice | None]):
    """Choose Pinning, Blocking, or Gating with a range; Escape cancels."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "cancel", "Cancel"),
        # Priority: Enter pins from the kinds or the range box; Space picks a kind.
        Binding("enter", "submit", "Pin", priority=True),
        Binding("1", "choose(0)", "Pinning", show=False),
        Binding("2", "choose(1)", "Blocking", show=False),
        Binding("3", "choose(2)", "Gating", show=False),
    ]

    def __init__(
        self,
        names: list[str],
        *,
        current: PinKind = PinKind.PINNING,
        version: str = "",
        note: str = "",
    ) -> None:
        super().__init__()
        self.names = names
        self.current = current
        self.version = version
        # Which selected packages cannot be pinned, and why.
        self.note = note

    @override
    def compose(self) -> ComposeResult:
        """Lay out the packages, the three kinds, the range, and the buttons."""
        packages = labels.counted(len(self.names), "Package")
        with Vertical(id="pin-dialog"):
            yield Static(labels.PIN_TITLE.format(packages=packages), id="pin-banner")
            yield Static(NameList.text(self.names), id="pin-names")
            if self.note:
                yield Static(self.note, id="pin-note", classes="note")
            with RadioSet(id="pin-kind"):
                for number, kind in enumerate(KINDS, start=1):
                    yield RadioButton(f"{number} {kind.label}", value=kind is self.current)
            yield Static("", id="pin-meaning")
            yield Input(
                self.version,
                placeholder="Version range for Gating, such as 1.2.*",
                id="pin-range",
            )
            yield Static("", id="pin-error")
            with Horizontal(id="pin-buttons"):
                yield Button(labels.CANCEL, id="cancel")
                yield Button(labels.PIN, id="pin", variant="primary")

    def on_mount(self) -> None:
        """Start on the kinds, with the range shown only for Gating."""
        self.query_one("#pin-error", Static).display = False
        self._show_range()
        self.query_one(RadioSet).focus()

    # Actions

    def action_cancel(self) -> None:
        """Close without pinning."""
        self.dismiss(None)

    def action_submit(self) -> None:
        """Pin with the chosen kind, unless Cancel has focus."""
        focused = self.focused
        if isinstance(focused, Button) and focused.id == "cancel":
            self.dismiss(None)
            return
        self._submit()

    def action_choose(self, index: int) -> None:
        """Pick a kind by number."""
        buttons = list(self.query(RadioButton))
        buttons[index].value = True
        if KINDS[index] is PinKind.GATING:
            self.query_one("#pin-range", Input).focus()

    # Events

    @on(RadioSet.Changed)
    def _kind_changed(self, _event: RadioSet.Changed) -> None:
        self._show_range()

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "pin":
            self._submit()
        else:
            self.dismiss(None)

    # Helpers

    def kind(self) -> PinKind:
        """The kind now chosen."""
        index = self.query_one(RadioSet).pressed_index
        return KINDS[index] if index >= 0 else PinKind.PINNING

    def _show_range(self) -> None:
        kind = self.kind()
        self.query_one("#pin-meaning", Static).update(kind.meaning)
        self.query_one("#pin-range", Input).display = kind is PinKind.GATING

    def _submit(self) -> None:
        kind = self.kind()
        if kind is not PinKind.GATING:
            self.dismiss(PinChoice(kind))
            return
        text = self.query_one("#pin-range", Input).value.strip()
        if not RANGE_PATTERN.match(text):
            error = self.query_one("#pin-error", Static)
            error.update("Enter a version, optionally ending in *, such as 1.2.* or 4.0.1.")
            error.display = True
            self.query_one("#pin-range", Input).focus()
            return
        self.dismiss(PinChoice(kind, text))


class ConfirmUnpin(ModalScreen[bool]):
    """Ask before removing pins; Enter or Y removes, Escape or N keeps them."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "answer(False)", "Keep Pins"),
        Binding("n", "answer(False)", "No", show=False),
        Binding("y", "answer(True)", "Yes, Unpin"),
    ]

    def __init__(self, names: list[str], *, note: str = "") -> None:
        super().__init__()
        self.names = names
        # Which selected packages have no pin, and so are left out.
        self.note = note

    @override
    def compose(self) -> ComposeResult:
        """Lay out the question, the names, and the two answers."""
        packages = labels.counted(len(self.names), "Package")
        with Vertical(id="pin-dialog"):
            yield Static(labels.UNPIN_TITLE.format(packages=packages), id="pin-banner")
            yield Static(NameList.text(self.names), id="pin-names")
            if self.note:
                yield Static(self.note, id="pin-note", classes="note")
            yield Static("WinGet may then upgrade them with 'upgrade all'.", id="pin-detail")
            with Horizontal(id="pin-buttons"):
                yield Button(labels.KEEP_PINS, id="no")
                yield Button(labels.CONFIRM_UNPIN, id="yes", variant="primary")

    def on_mount(self) -> None:
        """Start on Yes: removing a pin is easy to undo."""
        self.query_one("#yes", Button).focus()

    def action_answer(self, answer: bool) -> None:  # noqa: FBT001 - binding argument
        """Close with ``answer``."""
        self.dismiss(answer)

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")
