"""What every dialog with buttons shares: the arrow keys move between them."""

from __future__ import annotations

from typing import Any, ClassVar

from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import Button


class ButtonDialog(Screen[Any]):
    """Mix into a ``ModalScreen`` so Left and Right move between its buttons (UX-47).

    The keys are bound here, not on the buttons, so they still work after a click on
    the dialog's text has taken focus away. A widget that uses Left and Right itself,
    such as a text box, keeps them while it has focus.

    Name it after ``ModalScreen`` in a dialog's bases: Textual takes styles from the first.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("right", "move_button(1)", "Next Button", show=False),
        Binding("left", "move_button(-1)", "Previous Button", show=False),
    ]

    def action_move_button(self, step: int) -> None:
        """Focus the button ``step`` places along, stopping at the ends.

        With no button focused, start on the first, which is always the safe answer.
        """
        buttons = list(self.query(Button))
        focused = next((i for i, button in enumerate(buttons) if button.has_focus), None)
        index = 0 if focused is None else min(max(focused + step, 0), len(buttons) - 1)
        buttons[index].focus()
