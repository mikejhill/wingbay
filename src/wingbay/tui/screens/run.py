"""Run screen: live status for each item; cancel stops after the current one."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, ClassVar, Final, cast, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import DataTable, Footer, ProgressBar, RichLog, Static

from wingbay import labels
from wingbay.core.commands import WingetCommand
from wingbay.core.ports import CancelToken, Progress
from wingbay.core.service import Proposal
from wingbay.exceptions import AppError
from wingbay.models import DisplayText, ItemStatus, RunSummary
from wingbay.tui.widgets import FitTable, TitleBar

if TYPE_CHECKING:
    from wingbay.tui.app import WingbayApp

COLUMNS: Final = (("#", "seq"), ("Action", "action"), ("Package", "package"),
                  ("Route", "route"), ("Status", "status"), ("Detail", "detail"))  # fmt: skip
# Title Case status values with a mark, so success and failure never rely on color.
MARKS: Final = {ItemStatus.SUCCEEDED: " ✓", ItemStatus.FAILED: " ✗"}
STATUS_TEXT: Final = {
    status: labels.ITEM_STATUS[status.value] + MARKS.get(status, "") for status in ItemStatus
}


class RunScreen(Screen[RunSummary | None]):
    """Run the plan in a worker thread and show progress."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("c", "cancel", "Cancel After Current"),
        Binding("l", "toggle_log", "Log"),
        Binding("q", "hold", "Quit", show=False, priority=True),
        Binding("escape", "hold", "Back", show=False),
    ]

    def __init__(self, proposal: Proposal) -> None:
        super().__init__()
        self.proposal = proposal
        self.cancel = CancelToken()
        self._finished = 0
        self._started: set[int] = set()
        self._items = {item.seq: item for item in proposal.plan.items}
        self._transcript: list[str] = []

    @property
    def wingbay(self) -> WingbayApp:
        """The application, typed."""
        return cast("WingbayApp", self.app)

    @override
    def compose(self) -> ComposeResult:
        """Lay out status, progress, items, and the live log."""
        yield TitleBar()
        yield Static("", id="run-status")
        yield ProgressBar(total=len(self.proposal.plan), show_eta=False, id="run-progress")
        table = FitTable(
            id="run-items",
            flex={"package": 1, "detail": 2},
            minimums={"status": max(len(text) for text in STATUS_TEXT.values())},
        )
        yield table
        yield RichLog(id="run-log", wrap=True, markup=False, max_lines=2000)
        yield Footer()

    def on_mount(self) -> None:
        """Fill the table and start the run."""
        table = self.query_one("#run-items", DataTable)
        for label, key in COLUMNS:
            table.add_column(label, key=key)
        for item in self.proposal.plan.items:
            table.add_row(
                str(item.seq),
                item.action.label,
                DisplayText.cell(item.package.name),
                labels.ROUTES[item.route.value],
                STATUS_TEXT[ItemStatus.QUEUED],
                "",
                key=str(item.seq),
            )
        prompts = self.proposal.expected_prompts
        heading = labels.RUN_HEADING.format(items=labels.counted(len(self.proposal.plan), "Item"))
        if prompts:
            expect = labels.counted(prompts, "UAC Prompt")
            heading += "  ·  " + labels.RUN_PROMPTS.format(prompts=expect)
        self._status(heading)
        self.run_worker(self._run, thread=True, exclusive=True, group="run")

    # Actions

    def action_cancel(self) -> None:
        """Stop after the current item; a running installer is never killed."""
        if not self.cancel.is_cancelled:
            self.cancel.cancel()
            self._status("Stopping after the current item…")

    def action_toggle_log(self) -> None:
        """Show or hide the run log."""
        log = self.query_one("#run-log", RichLog)
        log.display = not log.display

    def action_hold(self) -> None:
        """Refuse to leave mid-run."""
        self.notify("A run is in progress. Press C to stop after the current item.")

    # Worker

    def _run(self) -> None:
        def report(progress: Progress) -> None:
            self.app.call_from_thread(self._progress, progress)

        try:
            summary = self.wingbay.service.run(self.proposal.plan, report, self.cancel)
        except AppError as err:  # the executor records item errors; this is a crash guard
            self.app.call_from_thread(self._crashed, str(err))
            return
        self.app.call_from_thread(self._finish, summary)

    # UI-thread callbacks

    def _finish(self, summary: RunSummary) -> None:
        """Hand the summary, with everything the log showed, to the Summary screen."""
        summary.transcript = list(self._transcript)
        self.dismiss(summary)

    def _log(self, text: str) -> None:
        """Write one timestamped line to the run log and keep it for the summary."""
        line = f"{datetime.now().astimezone():%H:%M:%S} {text}"
        self._transcript.append(line)
        self.query_one("#run-log", RichLog).write(line)

    def _progress(self, progress: Progress) -> None:
        if progress.output:
            for line in DisplayText.clean(progress.output).splitlines():
                self._log(f"[{progress.seq}]   {line}")
            return
        table = self.query_one("#run-items", DataTable)
        key = str(progress.seq)
        table.update_cell(key, "status", STATUS_TEXT[progress.status])
        detail = DisplayText.cell(progress.detail, limit=80)
        table.update_cell(key, "detail", detail)
        item = self._items.get(progress.seq)
        if progress.status is ItemStatus.RUNNING and progress.seq not in self._started:
            self._started.add(progress.seq)
            if item is not None:
                self._log(f"[{progress.seq}] $ {WingetCommand.text(item)}")
        self._log(f"[{progress.seq}] {progress.status}{': ' + detail if detail else ''}")
        if progress.status is ItemStatus.RUNNING:
            table.move_cursor(row=table.get_row_index(key))
        if progress.status.is_final:
            self._finished += 1
            self.query_one("#run-progress", ProgressBar).advance(1)
            if not self.cancel.is_cancelled:
                self._status(
                    labels.RUN_FINISHED.format(done=self._finished, total=len(self.proposal.plan))
                )

    def _crashed(self, message: str) -> None:
        self.notify(DisplayText.clean(message), severity="error", timeout=10)
        self.dismiss(None)

    def _status(self, text: str) -> None:
        self.query_one("#run-status", Static).update(text)
