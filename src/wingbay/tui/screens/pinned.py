"""Pinned package confirmation: asked once when a queue key would override pins."""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from typing import ClassVar, Final, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from wingbay import labels
from wingbay.planning import Step
from wingbay.shared import DisplayText
from wingbay.tui.screens.dialog import ButtonDialog

SHOWN_NAMES: Final = 8


class PinnedAnswer(StrEnum):
    """What to do with the pinned packages among the ones a key was pressed for."""

    SKIP = "skip"
    INCLUDE = "include"


class ConfirmPinned(ModalScreen[PinnedAnswer | None], ButtonDialog):
    """Ask before a package action is queued for pinned packages (UX-50, ADR-0039).

    Focus starts on the button that leaves the pinned packages alone: "Skip Pinned"
    when the step also fits other packages, which are then queued, and "Go Back"
    when it does not. Escape queues nothing at all and closes with None.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "go_back", "Go Back"),
    ]

    def __init__(self, step: Step, names: Sequence[str], *, others: bool) -> None:
        super().__init__()
        self.step = step
        self.names = tuple(names)
        # True when the step also fits packages that need no confirmation.
        self.others = others

    @override
    def compose(self) -> ComposeResult:
        """Lay out the question, the pinned packages, and the two answers."""
        count = len(self.names)
        shown = [f"  • {DisplayText.cell(name, limit=50)}" for name in self.names[:SHOWN_NAMES]]
        if count > SHOWN_NAMES:
            shown.append(f"  … and {count - SHOWN_NAMES} more")
        action = self.step.label
        packages = labels.counted(count, "Pinned Package")
        title = labels.CONFIRM_PINNED_TITLE.format(action=action, packages=packages)
        include = labels.INCLUDE_PINNED.format(action=action) if self.others else action
        with Vertical(id="pinned-dialog"):
            yield Static(title, id="pinned-banner")
            yield Static("\n".join(shown), id="pinned-names", markup=False)
            with Horizontal(id="pinned-buttons"):
                yield Button(
                    labels.SKIP_PINNED if self.others else labels.GO_BACK,
                    id="no",
                    variant="primary",
                )
                yield Button(include, id="yes", variant="warning")

    def on_mount(self) -> None:
        """Start on the answer that leaves the pinned packages alone."""
        self.query_one("#no", Button).focus()

    def action_go_back(self) -> None:
        """Close without queueing anything."""
        self.dismiss(None)

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "yes":
            self.dismiss(PinnedAnswer.INCLUDE)
        else:
            self.dismiss(PinnedAnswer.SKIP if self.others else None)
