"""Run screen: live status for each item; cancel stops after the current one."""

from __future__ import annotations

import queue
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, ClassVar, Final, cast, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import DataTable, Footer, ProgressBar, Static

from wingbay import labels, messages
from wingbay.core.commands import WingetCommand
from wingbay.core.ports import BrokerProblem, BrokerRecovery, CancelToken, Progress
from wingbay.core.service import Proposal
from wingbay.exceptions import AppError, RunDeclinedError
from wingbay.models import DisplayText, ItemStatus, PinStepResult, RunSummary, Step
from wingbay.tui.screens.broker import BrokerDialog, BrokerLostDialog
from wingbay.tui.steps import ReviewRow
from wingbay.tui.widgets import FitTable, LiveLog, TitleBar, say

if TYPE_CHECKING:
    from wingbay.tui.app import WingbayApp

COLUMNS: Final = (("#", "seq"), ("Action", "action"), ("Package", "package"),
                  ("Route", "route"), ("Status", "status"), ("Detail", "detail"))  # fmt: skip
# How often a waiting question checks whether the run was interrupted.
ANSWER_SECONDS: Final = 0.2
# Title Case status values with a mark, so success and failure never rely on color.
MARKS: Final = {ItemStatus.SUCCEEDED: " ✓", ItemStatus.FAILED: " ✗"}
STATUS_TEXT: Final = {
    status: labels.ITEM_STATUS[status.value] + MARKS.get(status, "") for status in ItemStatus
}


class RunScreen(Screen[RunSummary | None]):
    """Run the plan in a worker thread and show progress."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("c", "cancel", "Cancel After Current"),
        Binding("s", "skip", "Skip Waiting", show=False),
        Binding("l", "toggle_log", "Log"),
        Binding("m", "maximize_log", "Maximize Log"),
        Binding("q", "hold", "Quit", show=False, priority=True),
        Binding("escape", "restore", "Back", show=False),
    ]

    def __init__(self, proposal: Proposal) -> None:
        super().__init__()
        self.proposal = proposal
        self.cancel = CancelToken()
        # True when the user went back instead of running without the broker.
        self.declined = False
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
        yield ProgressBar(total=self.proposal.steps, show_eta=False, id="run-progress")
        table = FitTable(
            id="run-items",
            flex={"package": 1, "detail": 2},
            minimums={"status": max(len(text) for text in STATUS_TEXT.values())},
        )
        yield table
        yield LiveLog(id="run-log")
        yield Footer()

    def on_mount(self) -> None:
        """Fill the table and start the run."""
        table = self.query_one("#run-items", DataTable)
        for label, key in COLUMNS:
            table.add_column(label, key=key)
        number = 0
        for number, row in enumerate(ReviewRow.all(self.proposal), start=1):
            key = (
                str(row.item.seq)
                if row.item is not None
                else self.pin_key(row.step, row.package.id)
            )
            route = (
                labels.ROUTES[row.item.route.value] if row.item is not None else labels.PIN_ROUTE
            )
            table.add_row(
                str(number),
                row.step.label,
                DisplayText.cell(row.package.name),
                route,
                STATUS_TEXT[ItemStatus.QUEUED],
                "",
                key=key,
            )
        prompts = self.proposal.expected_prompts
        heading = messages.RUN_HEADING.format(items=labels.counted(number, "step"))
        if prompts:
            expect = labels.counted(prompts, "UAC prompt")
            heading += "  ·  " + messages.RUN_PROMPTS.format(prompts=expect)
        self._status(heading)
        self.run_worker(self._run, thread=True, exclusive=True, group="run")

    # Actions

    def action_cancel(self) -> None:
        """Stop after the current item; a running installer is never killed."""
        if not self.cancel.is_cancelled:
            self.cancel.cancel()
            self._status(messages.RUN_STOPPING)

    def action_toggle_log(self) -> None:
        """Show or hide the run log."""
        log = self.query_one("#run-log", LiveLog)
        log.display = not log.display
        self.remove_class("log-maximized")

    def action_maximize_log(self) -> None:
        """Give the log the room of the step list, or give it back."""
        log = self.query_one("#run-log", LiveLog)
        log.display = True
        self.toggle_class("log-maximized")
        maximized = self.has_class("log-maximized")
        (log if maximized else self.query_one("#run-items", DataTable)).focus()

    def action_restore(self) -> None:
        """Escape gives a maximized log's room back; a run cannot be left."""
        if self.has_class("log-maximized"):
            self.action_maximize_log()
        else:
            self.action_hold()

    def interrupt(self) -> None:
        """End the current WinGet command and start nothing else; installers are not killed."""
        if not self.cancel.is_interrupted:
            self.cancel.interrupt()
            self._status(messages.RUN_INTERRUPTED)

    def action_hold(self) -> None:
        """Refuse to leave mid-run."""
        say(self.app, "A run is in progress. c stops after the current item; Ctrl+C stops now.")

    def action_skip(self) -> None:
        """Skip the step that waits for another installation to finish."""
        self.cancel.skip()

    # Worker

    def _run(self) -> None:
        def report(progress: Progress) -> None:
            self._hand(self._progress, progress)

        def report_pin(result: PinStepResult) -> None:
            self._hand(self._pin_progress, result)

        try:
            summary = self.wingbay.service.run_queue(
                self.proposal, report, self.cancel, report_pin, self._ask, lost=self._lost
            )
        except RunDeclinedError:
            self.declined = True
            self._hand(self.dismiss, None)
            return
        except AppError as err:  # the executor records item errors; this is a crash guard
            self._hand(self._crashed, str(err))
            return
        self._hand(self._finish, summary)

    def _ask(self, problem: BrokerProblem) -> bool:
        """Ask whether to run without the broker; waits in the worker thread."""
        answers: queue.Queue[bool | None] = queue.Queue()
        dialog = BrokerDialog(problem, len(self.proposal.plan.admin_items))
        self._hand(lambda: self.app.push_screen(dialog, answers.put))
        while not self.cancel.is_cancelled:
            try:
                return answers.get(timeout=ANSWER_SECONDS) is True
            except queue.Empty:
                continue
        return False

    def _lost(self, problem: BrokerProblem, steps: int) -> BrokerRecovery:
        """Ask what to do now that the broker stopped; waits in the worker thread."""
        answers: queue.Queue[BrokerRecovery | None] = queue.Queue()
        dialog = BrokerLostDialog(problem, steps)
        self._hand(lambda: self.app.push_screen(dialog, answers.put))
        while not self.cancel.is_cancelled:
            try:
                return answers.get(timeout=ANSWER_SECONDS) or BrokerRecovery.STOP
            except queue.Empty:
                continue
        return BrokerRecovery.STOP

    def _hand[**P](
        self, callback: Callable[P, object], /, *args: P.args, **kwargs: P.kwargs
    ) -> None:
        """Hand something to the UI thread; drop it once the screen is closing."""

        def show() -> None:
            if all(self.query(part) for part in ("#run-status", "#run-items", "#run-log")):
                callback(*args, **kwargs)

        self.app.call_from_thread(show)

    # UI-thread callbacks

    def _finish(self, summary: RunSummary) -> None:
        """Hand the summary, with everything the log showed, to the Summary screen."""
        summary.transcript = list(self._transcript)
        self.dismiss(summary)

    def _log(self, text: str) -> None:
        """Write one timestamped line to the run log and keep it for the summary."""
        line = f"{datetime.now().astimezone():%H:%M:%S} {text}"
        self._transcript.append(line)
        self.query_one("#run-log", LiveLog).add(line)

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
        if progress.status.is_final:
            text = labels.ITEM_STATUS[progress.status.value]
            self._log(f"[{progress.seq}] {text}{': ' + detail if detail else ''}")
        if progress.status is ItemStatus.RUNNING:
            table.move_cursor(row=table.get_row_index(key))
        if progress.status.is_final:
            self._finished += 1
            self.query_one("#run-progress", ProgressBar).advance(1)
            if not self.cancel.is_cancelled:
                self._status(
                    messages.RUN_FINISHED.format(done=self._finished, total=self.proposal.steps)
                )

    @staticmethod
    def pin_key(step: Step, package_id: str) -> str:
        """The row key of a pin change."""
        return f"{step.value}:{package_id}"

    def _pin_progress(self, result: PinStepResult) -> None:
        """Show a pin change starting or finishing."""
        table = self.query_one("#run-items", DataTable)
        key = self.pin_key(result.step, result.package.id)
        table.update_cell(key, "status", STATUS_TEXT[result.status])
        table.update_cell(
            key, "detail", DisplayText.cell(result.message or result.detail, limit=80)
        )
        where = f"[{result.step.label}]"
        if result.status is ItemStatus.RUNNING:
            table.move_cursor(row=table.get_row_index(key))
            self._log(f"{where} {result.package.id} {result.detail}".rstrip())
            return
        detail = f": {result.message}" if result.message else ""
        self._log(f"{where} {result.package.id} {result.status}{detail}")
        self._finished += 1
        self.query_one("#run-progress", ProgressBar).advance(1)
        if not self.cancel.is_cancelled:
            self._status(
                messages.RUN_FINISHED.format(done=self._finished, total=self.proposal.steps)
            )

    def _crashed(self, message: str) -> None:
        self.notify(DisplayText.clean(message), severity="error", timeout=10)
        self.dismiss(None)

    def _status(self, text: str) -> None:
        self.query_one("#run-status", Static).update(text)
