"""Broker dialogs: before a run when the broker cannot run, and during one when it stops."""

from __future__ import annotations

from typing import ClassVar, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from wingbay import labels, messages
from wingbay.runs import BrokerProblem, BrokerRecovery
from wingbay.shared import DisplayText
from wingbay.tui.screens.dialog import ButtonDialog


class BrokerDialog(ModalScreen[bool], ButtonDialog):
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


class BrokerLostDialog(ModalScreen[BrokerRecovery], ButtonDialog):
    """Ask what to do when the broker stopped before the next administrator step.

    Focus starts on "Restart Broker"; Escape stops the run, so nothing else changes.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", f"answer('{BrokerRecovery.STOP.value}')", "Stop Run"),
        Binding("r", f"answer('{BrokerRecovery.RESTART.value}')", "Restart Broker"),
        Binding("o", f"answer('{BrokerRecovery.ONE_BY_ONE.value}')", "Prompt for Each"),
    ]

    def __init__(self, problem: BrokerProblem, steps: int) -> None:
        super().__init__()
        self.problem = problem
        self.steps = steps

    @override
    def compose(self) -> ComposeResult:
        """Lay out the reason, the choices, and the three answers."""
        reason = DisplayText.clean(self.problem.reason, limit=300)
        with Vertical(id="broker-dialog"):
            yield Static(labels.BROKER_LOST_TITLE, id="broker-banner")
            yield Static(
                messages.BROKER_LOST.format(reason=reason, steps=self.steps),
                id="broker-reason",
                markup=False,
            )
            yield Static(messages.BROKER_LOST_CHOICES, id="broker-without")
            with Horizontal(id="broker-buttons"):
                yield Button(labels.STOP_RUN, id=BrokerRecovery.STOP.name)
                yield Button(
                    labels.ONE_BY_ONE, id=BrokerRecovery.ONE_BY_ONE.name, variant="warning"
                )
                yield Button(
                    labels.RESTART_BROKER, id=BrokerRecovery.RESTART.name, variant="primary"
                )

    def on_mount(self) -> None:
        """Start on restarting the broker."""
        self.query_one(f"#{BrokerRecovery.RESTART.name}", Button).focus()

    def action_answer(self, answer: str) -> None:
        """Close with ``answer``."""
        self.dismiss(BrokerRecovery(answer))

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        self.dismiss(BrokerRecovery[str(event.button.id)])
