"""Package details: what the highlighted package is, in full."""

from __future__ import annotations

from typing import ClassVar, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Static

from wingbay.shared import DisplayText
from wingbay.tui.widgets import LoadingBar


class DetailsDialog(ModalScreen[None]):
    """Everything the grid knows about one package; Escape closes it."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape,enter,d,q", "close", "Close"),
    ]

    def __init__(self, package_id: str, name: str, body: Content, *, loading: bool) -> None:
        super().__init__()
        self.package_id = package_id
        self._title = DisplayText.cell(name, limit=80)
        self._body = body
        self._waiting = loading

    @override
    def compose(self) -> ComposeResult:
        """Lay out the name, the facts, and how to close."""
        with VerticalScroll(id="details-dialog"):
            yield Static(self._title, id="details-title", markup=False)
            yield Static(self._body, id="details-body")
            yield LoadingBar(id="details-loading")
            yield Static("Escape or q closes this.", id="details-hint")

    def on_mount(self) -> None:
        """Show that more facts are on their way, when they are."""
        if self._waiting:
            self.query_one(LoadingBar).start()

    def show(self, body: Content, *, loading: bool) -> None:
        """Replace the facts after a background read; ``loading`` while another still runs."""
        self.query_one("#details-body", Static).update(body)
        # A quick read can finish before the dialog is mounted, which would start the bar.
        self._waiting = loading
        if not loading:
            self.query_one(LoadingBar).stop()

    def action_close(self) -> None:
        """Close the dialog."""
        self.dismiss(None)
