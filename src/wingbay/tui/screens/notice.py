"""The notice before the first run: third-party installers, agreements, and no warranty."""

from __future__ import annotations

from typing import ClassVar, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from wingbay import labels, messages
from wingbay.tui.screens.dialog import ButtonDialog


class NoticeDialog(ModalScreen[bool], ButtonDialog):
    """Say what running installers means before the first run (UX-41).

    Focus starts on "Go Back"; Enter and Escape answer it. Only ``y``, a click on
    "I Understand", or moving to it and pressing Enter goes on, which the caller records
    so the notice shows once.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "answer(False)", "Go Back"),
        Binding("y", "answer(True)", "I Understand"),
    ]

    @override
    def compose(self) -> ComposeResult:
        """Lay out the notice and the two answers."""
        with Vertical(id="risk-dialog"):
            yield Static(labels.NOTICE_TITLE, id="risk-banner")
            with VerticalScroll(id="risk-list"):
                for line in messages.NOTICE_LINES:
                    yield Static(line, classes="risk-line", markup=False)
            yield Static(messages.NOTICE_ONCE, id="risk-once")
            with Horizontal(id="risk-buttons"):
                yield Button(labels.GO_BACK, id="no", variant="primary")
                yield Button(labels.I_UNDERSTAND, id="yes", variant="warning")

    def on_mount(self) -> None:
        """Start on the safe answer."""
        self.query_one("#no", Button).focus()

    def action_answer(self, answer: bool) -> None:  # noqa: FBT001 - binding argument
        """Close with ``answer``."""
        self.dismiss(answer)

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")
