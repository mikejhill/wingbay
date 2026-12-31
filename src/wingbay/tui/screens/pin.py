"""Pin dialog: choose the kind of pin to queue for packages."""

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
from wingbay.pins import RANGE_PATTERN, PinKind
from wingbay.shared import DisplayText
from wingbay.tui.screens.dialog import ButtonDialog

SHOWN_NAMES: Final = 8
KINDS: Final = tuple(PinKind)
# One line per kind, shown beside its button.
MEANINGS: Final = "\n".join(kind.meaning for kind in KINDS)


# For packages that are already pinned: what Unpin does, beside its button.
UNPIN_MEANING: Final = "Remove the pin"


@dataclass(frozen=True, slots=True)
class PinChoice:
    """The pin the user chose: its kind and a gating pin's range, or no kind to unpin."""

    kind: PinKind | None
    version: str | None = None

    @property
    def unpins(self) -> bool:
        """True when the user chose to remove the pin."""
        return self.kind is None


class NameList:
    """The package names a dialog acts on, shortened past a few."""

    @staticmethod
    def text(names: list[str]) -> str:
        """Bullet lines for up to eight names, then a count of the rest."""
        shown = [f"  • {DisplayText.cell(name, limit=60)}" for name in names[:SHOWN_NAMES]]
        if len(names) > SHOWN_NAMES:
            shown.append(f"  … and {len(names) - SHOWN_NAMES} more")
        return "\n".join(shown)


class PinDialog(ModalScreen[PinChoice | None], ButtonDialog):
    """Choose Pinning, Blocking, or Gating with a range to queue; Escape cancels.

    For packages that are all pinned already, Unpin comes first and is chosen,
    so ``p`` then Enter unpins, and picking a kind changes the pin instead.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "cancel", "Cancel"),
        # Priority: Enter pins from the kinds or the range box; Space picks a kind.
        Binding("enter", "submit", "Queue", priority=True),
        Binding("0", "unpin", "Unpin", show=False),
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
        pinned: bool = False,
    ) -> None:
        super().__init__()
        # True when every package is pinned: Unpin is offered first, and chosen.
        self.pinned = pinned
        self.names = names
        self.current = current
        self.version = version
        # Which selected packages cannot be pinned, and why.
        self.note = note

    @override
    def compose(self) -> ComposeResult:
        """Lay out the packages, the three kinds, the range, and the buttons."""
        packages = labels.counted(len(self.names), "Package")
        title = labels.CHANGE_PIN_TITLE if self.pinned else labels.PIN_TITLE
        with Vertical(id="pin-dialog"):
            yield Static(title.format(packages=packages), id="pin-banner")
            yield Static(NameList.text(self.names), id="pin-names")
            if self.note:
                yield Static(self.note, id="pin-note", classes="note")
            with Horizontal(id="pin-kinds"):
                with RadioSet(id="pin-kind"):
                    if self.pinned:
                        yield RadioButton(f"0 {labels.UNPIN}", value=True)
                    for number, kind in enumerate(KINDS, start=1):
                        chosen = kind is self.current and not self.pinned
                        mark = f" {labels.CURRENT}" if self.pinned and kind is self.current else ""
                        yield RadioButton(f"{number} {kind.label}{mark}", value=chosen)
                # One description beside each kind, on the same line as its button.
                meanings = f"{UNPIN_MEANING}\n{MEANINGS}" if self.pinned else MEANINGS
                yield Static(meanings, id="pin-meanings")
            yield Input(
                self.version,
                placeholder="Version range for Gating, such as 1.2.*",
                id="pin-range",
            )
            yield Static("", id="pin-error")
            with Horizontal(id="pin-buttons"):
                yield Button(labels.CANCEL, id="cancel")
                yield Button(self._button_label(), id="pin", variant="primary")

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
        buttons[index + self._offset].value = True
        if KINDS[index] is PinKind.GATING:
            self.query_one("#pin-range", Input).focus()

    # Events

    def action_unpin(self) -> None:
        """Pick Unpin, when the packages are pinned."""
        if self.pinned:
            next(iter(self.query(RadioButton))).value = True

    @on(RadioSet.Changed)
    def _kind_changed(self, _event: RadioSet.Changed) -> None:
        self._show_range()
        self.query_one("#pin", Button).label = self._button_label()

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "pin":
            self._submit()
        else:
            self.dismiss(None)

    # Helpers

    @property
    def _offset(self) -> int:
        """Where the kinds start among the buttons: after Unpin, when it shows."""
        return 1 if self.pinned else 0

    def kind(self) -> PinKind | None:
        """The kind now chosen, or None for Unpin."""
        if not self.is_mounted:
            return None if self.pinned else self.current
        index = self.query_one(RadioSet).pressed_index - self._offset
        if index < 0:
            return None if self.pinned else PinKind.PINNING
        return KINDS[index]

    def _button_label(self) -> str:
        return labels.QUEUE_UNPIN if self.kind() is None else labels.QUEUE_PIN

    def _show_range(self) -> None:
        self.query_one("#pin-range", Input).display = self.kind() is PinKind.GATING

    def _submit(self) -> None:
        kind = self.kind()
        if kind is None or kind is not PinKind.GATING:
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
