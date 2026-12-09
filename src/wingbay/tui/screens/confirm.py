"""Uninstall confirmation: the safe answer is the default."""

from __future__ import annotations

from typing import ClassVar, Final, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from wingbay import labels
from wingbay.models import DisplayText

SHOWN_NAMES: Final = 8


class ConfirmUninstall(ModalScreen[bool]):
    """Ask before removing packages.

    Focus starts on "No"; Enter and Escape answer No. Only Y or a click on
    "Yes, uninstall" proceeds, and the Yes button cannot take focus, so no
    stray Enter or Tab sequence can confirm.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "answer(False)", "Keep Them"),
        Binding("n", "answer(False)", "No", show=False),
        Binding("y", "answer(True)", "Yes, Uninstall"),
    ]

    def __init__(self, names: list[str]) -> None:
        super().__init__()
        self.names = names

    @override
    def compose(self) -> ComposeResult:
        """Lay out the warning and the two answers."""
        count = len(self.names)
        shown = [f"  • {DisplayText.cell(name, limit=60)}" for name in self.names[:SHOWN_NAMES]]
        if count > SHOWN_NAMES:
            shown.append(f"  … and {count - SHOWN_NAMES} more")
        with Vertical(id="confirm-dialog"):
            yield Static(
                labels.UNINSTALL_TITLE.format(packages=labels.counted(count, "Package")),
                id="confirm-banner",
            )
            yield Static("\n".join(shown), id="confirm-names")
            yield Static("This removes the programs from this PC.", id="confirm-detail")
            with Horizontal(id="confirm-buttons"):
                yield Button(labels.KEEP_PACKAGES, id="no", variant="primary")
                yes = Button(labels.CONFIRM_UNINSTALL, id="yes", variant="error")
                yes.can_focus = False
                yield yes

    def on_mount(self) -> None:
        """Start on the safe answer."""
        self.query_one("#no", Button).focus()

    def action_answer(self, answer: bool) -> None:  # noqa: FBT001 - binding argument
        """Close with ``answer``."""
        self.dismiss(answer)

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")
