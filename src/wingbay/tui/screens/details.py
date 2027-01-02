"""Package details: what the highlighted package is, and what its update changes."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from typing import ClassVar, Final, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Static
from textual.worker import get_current_worker

from wingbay import labels
from wingbay.packages import CatalogError, ReleaseHistory
from wingbay.shared import DisplayText
from wingbay.tui.widgets import LoadingBar

logger = logging.getLogger(__name__)

LOADING_NOTES: Final = "Loading release notes…"
NOTES_FAILED: Final = "The release notes could not be read."


class NotesText:
    """Write release notes for the dialog."""

    @classmethod
    def of(cls, history: ReleaseHistory, *, note: str = "") -> Content:
        """Each version with its notes and link, then the versions without any, then ``note``."""
        parts = [
            Content("\n").join(
                [
                    Content.styled(DisplayText.cell(release.version), "bold"),
                    *([Content(release.text.expandtabs(4))] if release.text is not None else []),
                    *(
                        [Content.styled(release.url, "$text-muted")]
                        if release.url is not None
                        else []
                    ),
                ]
            )
            for release in history.releases
            if not release.is_empty
        ]
        parts.extend(Content.styled(line, "$text-muted") for line in cls._gaps(history))
        if note:
            parts.append(Content.styled(note, "$text-muted"))
        return Content("\n\n").join(parts)

    @staticmethod
    def _gaps(history: ReleaseHistory) -> Iterator[str]:
        """Say which versions have no notes, and how many are left out."""
        silent = [release.version for release in history.releases if release.is_empty]
        if silent:
            versions = ", ".join(DisplayText.cell(v) for v in silent if v is not None)
            yield f"WinGet has no release notes for {versions or 'this package'}."
        if history.older:
            noun = "version is" if history.older == 1 else "versions are"
            yield f"{history.older} older {noun} not shown."


class DetailsDialog(ModalScreen[None]):
    """Everything known about one package; Escape closes it."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape,enter,d,q", "close", "Close"),
        Binding("j", "scroll(1)", "Scroll Down", show=False),
        Binding("k", "scroll(-1)", "Scroll Up", show=False),
    ]

    def __init__(
        self,
        package_id: str,
        name: str,
        body: Content,
        read_notes: Callable[[], Iterator[ReleaseHistory]] | None = None,
        *,
        loading: bool,
    ) -> None:
        super().__init__()
        self.package_id = package_id
        self._title = DisplayText.cell(name, limit=80)
        self._body = body
        self._read_notes = read_notes
        # What is still being read: the facts, and the release notes.
        self._reading_facts = loading
        self._reading_notes = read_notes is not None

    @override
    def compose(self) -> ComposeResult:
        """Lay out the name, the facts, the release notes, and how to close."""
        with VerticalScroll(id="details-dialog"):
            yield Static(self._title, id="details-title", markup=False)
            yield Static(self._body, id="details-body")
            if self._read_notes is not None:
                yield Static(labels.RELEASE_NOTES, id="details-notes-title")
                yield Static(Content.styled(LOADING_NOTES, "$text-muted"), id="details-notes")
            yield LoadingBar(id="details-loading")
            yield Static("Up and Down scroll; Escape or q closes this.", id="details-hint")

    def on_mount(self) -> None:
        """Read the release notes in the background; closing the dialog stops that."""
        self._render_loading()
        read = self._read_notes
        if read is not None:
            self.run_worker(lambda: self._load_notes(read), thread=True, group="notes")

    def show(self, body: Content, *, loading: bool) -> None:
        """Replace the facts after a background read; ``loading`` while another still runs."""
        self.query_one("#details-body", Static).update(body)
        self._reading_facts = loading
        self._render_loading()

    def _render_loading(self) -> None:
        """Show the bar while anything is still being read."""
        for bar in self.query(LoadingBar):
            if self._reading_facts or self._reading_notes:
                bar.start()
            else:
                bar.stop()

    def action_scroll(self, lines: int) -> None:
        """Scroll by ``lines``."""
        self.query_one("#details-dialog").scroll_relative(y=lines, animate=False)

    def action_close(self) -> None:
        """Close the dialog."""
        self.dismiss(None)

    def _load_notes(self, read: Callable[[], Iterator[ReleaseHistory]]) -> None:
        """Show each version's notes as they arrive."""
        worker = get_current_worker()
        history, note = ReleaseHistory(), ""
        try:
            for history in read():
                if worker.is_cancelled:
                    return
                self.app.call_from_thread(
                    self._show_notes, NotesText.of(history, note=LOADING_NOTES)
                )
        except CatalogError as err:
            logger.info("No release notes for %s: %s", self.package_id, err)
            note = NOTES_FAILED
        if not worker.is_cancelled:
            self.app.call_from_thread(self._notes_read, NotesText.of(history, note=note))

    def _show_notes(self, text: Content) -> None:
        """Replace the release notes unless the dialog is closing."""
        for notes in self.query("#details-notes").results(Static):
            notes.update(text)

    def _notes_read(self, text: Content) -> None:
        """Show the finished release notes, or why they could not be read."""
        self._show_notes(text)
        self._reading_notes = False
        self._render_loading()
