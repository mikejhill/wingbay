"""Broker warning: shown before anything runs when the broker cannot run the admin steps."""

from __future__ import annotations

from typing import ClassVar, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from wingbay import labels, messages
from wingbay.core.ports import BrokerProblem
from wingbay.models import DisplayText


class BrokerDialog(ModalScreen[bool]):
    """Ask whether to go back or to run with one UAC prompt per admin step.

    Focus starts on "Go Back"; Enter and Escape answer it.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "answer(False)", "Go Back"),
        Binding("y", "answer(True)", "Continue Without It"),
    ]

    def __init__(self, problem: BrokerProblem, prompts: int) -> None:
        super().__init__()
        self.problem = problem
        self.prompts = prompts

    @override
    def compose(self) -> ComposeResult:
        """Lay out the reason, the fix, and the two answers."""
        reason = DisplayText.clean(self.problem.reason, limit=300)
        prompts = labels.counted(self.prompts, "UAC prompt")
        with Vertical(id="broker-dialog"):
            yield Static(labels.BROKER_TITLE, id="broker-banner")
            yield Static(messages.BROKER_PROBLEM.format(reason=reason), id="broker-reason")
            if self.problem.fix:
                yield Static(self.problem.fix, id="broker-fix", markup=False)
            yield Static(messages.BROKER_WITHOUT.format(prompts=prompts), id="broker-without")
            with Horizontal(id="broker-buttons"):
                yield Button(labels.GO_BACK, id="no", variant="primary")
                yield Button(labels.CONTINUE_WITHOUT, id="yes", variant="warning")

    def on_mount(self) -> None:
        """Start on the safe answer."""
        self.query_one("#no", Button).focus()

    def action_answer(self, answer: bool) -> None:  # noqa: FBT001 - binding argument
        """Close with ``answer``."""
        self.dismiss(answer)

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")
