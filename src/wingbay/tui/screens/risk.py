"""WinGet setting notice: shown once, before a run, for each setting that skips a check."""

from __future__ import annotations

from typing import ClassVar, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from wingbay import labels, messages
from wingbay.risks import RiskySetting
from wingbay.tui.screens.dialog import ButtonDialog


class RiskDialog(ModalScreen[bool], ButtonDialog):
    """Explain each risky setting and ask whether to go back or to continue.

    Focus starts on "Go Back"; Enter and Escape answer it. Continuing is the
    user's acknowledgement, which the caller records.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "answer(False)", "Go Back"),
        Binding("y", "answer(True)", "Continue"),
    ]

    def __init__(self, risks: tuple[RiskySetting, ...]) -> None:
        super().__init__()
        self.risks = risks

    @override
    def compose(self) -> ComposeResult:
        """Lay out each setting with its fix, what it means for Wingbay, and the answers."""
        with Vertical(id="risk-dialog"):
            yield Static(labels.RISK_TITLE, id="risk-banner")
            with VerticalScroll(id="risk-list"):
                for risk in self.risks:
                    on = messages.RISK_ON.format(name=risk.name, allows=risk.allows, flag=risk.flag)
                    yield Static(f"{on} {messages.RISK_SAFE}", classes="risk-line", markup=False)
                    yield Static(risk.fix, classes="risk-line", markup=False)
            yield Static(messages.RISK_ONCE, id="risk-once")
            with Horizontal(id="risk-buttons"):
                yield Button(labels.GO_BACK, id="no", variant="primary")
                yield Button(labels.CONTINUE, id="yes", variant="warning")

    def on_mount(self) -> None:
        """Start on the safe answer."""
        self.query_one("#no", Button).focus()

    def action_answer(self, answer: bool) -> None:  # noqa: FBT001 - binding argument
        """Close with ``answer``."""
        self.dismiss(answer)

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")
