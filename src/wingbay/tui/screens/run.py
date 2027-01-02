"""Run screen: live status for each item; cancel stops after the current one."""

from __future__ import annotations

import queue
import time
from collections.abc import Callable
from concurrent.futures import CancelledError
from datetime import datetime
from typing import ClassVar, Final, cast, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.content import Content
from textual.screen import Screen
from textual.widgets import DataTable, Footer, ProgressBar, Static

from wingbay import labels, messages
from wingbay.planning import Step, WingetCommand
from wingbay.runs import (
    BrokerProblem,
    BrokerRecovery,
    CancelToken,
    ItemStatus,
    PinStepResult,
    Progress,
    Proposal,
    RunDeclinedError,
    RunLog,
    RunSummary,
)
from wingbay.shared import AppError, DisplayText, Duration
from wingbay.tui.desktop import Desktop, desktop_of
from wingbay.tui.host import AppHost
from wingbay.tui.screens.broker import BrokerDialog, BrokerLostDialog
from wingbay.tui.steps import ReviewRow
from wingbay.tui.widgets import FitTable, LiveLog, TitleBar, say

COLUMNS: Final = (("#", "seq"), ("Action", "action"), ("Package", "package"),
                  ("Route", "route"), ("Status", "status"), ("Detail", "detail"))  # fmt: skip
# How often a waiting question checks whether the run was interrupted.
ANSWER_SECONDS: Final = 0.2
# How often a running step's time is redrawn, and how long it runs before it shows one.
TICK_SECONDS: Final = 1.0
SHOW_TIME_AFTER: Final = 5.0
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
        Binding("o", "open_folder", "Log Folder"),
        Binding("p", "copy_log_path", "Copy Log Path"),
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
        # The run's log file, once it exists.
        self._log_path: str | None = None
        # The running item's row, what it is doing, and since when.
        self._doing: tuple[str, str, float] | None = None

    @property
    def wingbay(self) -> AppHost:
        """The application, typed."""
        return cast("AppHost", self.app)

    @property
    def desktop(self) -> Desktop:
        """The desktop helpers the app carries."""
        return desktop_of(self.app)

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
                DisplayText.cell(row.title),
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
        self.query_one("#run-log", LiveLog).border_title = labels.RUN_LOG
        self.set_interval(TICK_SECONDS, self._tick)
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

    def action_open_folder(self) -> None:
        """Show the run's log file in its folder."""
        if self._log_path is None:
            say(self.app, messages.RUN_NO_LOG)
        elif not self.desktop.reveal(self._log_path):
            say(self.app, messages.RUN_LOG_GONE, warning=True)

    def action_copy_log_path(self) -> None:
        """Copy the log file's path, so another program can follow the file."""
        if self._log_path is None:
            say(self.app, messages.RUN_NO_LOG)
            return
        self.desktop.copy(self.app, self._log_path)
        say(self.app, messages.COPIED_PATH)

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

        def log_opened(path: str) -> None:
            self._hand(self._show_log_path, path)

        try:
            summary = self.wingbay.service.run_queue(
                self.proposal,
                report,
                self.cancel,
                report_pin,
                self._ask,
                lost=self._lost,
                log_opened=log_opened,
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
        """Hand something to the UI thread; drop it once the screen is closing.

        After the app quit mid-run, the worker still has to record how the step ended,
        so a screen that is gone must not stop it.
        """

        def show() -> None:
            if all(self.query(part) for part in ("#run-status", "#run-items", "#run-log")):
                callback(*args, **kwargs)

        try:
            self.app.call_from_thread(show)
        except (RuntimeError, CancelledError):
            if self.is_running:
                raise

    # UI-thread callbacks

    def _finish(self, summary: RunSummary) -> None:
        """Hand the summary, with everything the log showed, to the Summary screen."""
        summary.transcript = list(self._transcript)
        self.dismiss(summary)

    def _show_log_path(self, path: str) -> None:
        """Name the log file on the log's border."""
        self._log_path = path
        self.query_one("#run-log", LiveLog).border_subtitle = Content(path)

    def _log(self, title: str, text: str) -> None:
        """Write one line about the package ``title`` to the log; the summary keeps it too."""
        line = f"{datetime.now().astimezone():%H:%M:%S} [{RunLog.name(title)}] {text}"
        self._transcript.append(line)
        self.query_one("#run-log", LiveLog).add(line)

    def _progress(self, progress: Progress) -> None:
        item = self._items[progress.seq]
        if progress.output:
            for line in DisplayText.clean(progress.output).splitlines():
                self._log(item.title, f"  {line}")
            return
        table = self.query_one("#run-items", DataTable)
        key = str(progress.seq)
        table.update_cell(key, "status", STATUS_TEXT[progress.status])
        detail = DisplayText.cell(progress.detail, limit=80)
        table.update_cell(key, "detail", detail)
        running = progress.status is ItemStatus.RUNNING and detail
        self._doing = (key, detail, time.monotonic()) if running else None
        if progress.status is ItemStatus.RUNNING and progress.seq not in self._started:
            self._started.add(progress.seq)
            table.move_cursor(row=table.get_row_index(key))
            self._log(item.title, f"$ {WingetCommand.text(item)}")
        if progress.status.is_final:
            text = labels.ITEM_STATUS[progress.status.value]
            # The table's detail is cut to one short line; the log has room for all of it.
            reason = DisplayText.cell(progress.detail, limit=2000)
            self._log(item.title, f"{text}{': ' + reason if reason else ''}")
            self._finished += 1
            self.query_one("#run-progress", ProgressBar).advance(1)
            if not self.cancel.is_cancelled:
                self._status(
                    messages.RUN_FINISHED.format(done=self._finished, total=self.proposal.steps)
                )

    def _tick(self) -> None:
        """Show how long the running item has been at what it is doing."""
        if self._doing is None:
            return
        key, detail, since = self._doing
        elapsed = time.monotonic() - since
        if elapsed >= SHOW_TIME_AFTER:
            text = f"{detail} · {Duration.text(elapsed)}"
            self.query_one("#run-items", DataTable).update_cell(key, "detail", text)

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
        name, step = result.package.name, result.step.label
        if result.status is ItemStatus.RUNNING:
            table.move_cursor(row=table.get_row_index(key))
            self._log(name, f"{step} {result.detail}".rstrip())
            return
        detail = f": {result.message}" if result.message else ""
        self._log(name, f"{step} {result.status}{detail}")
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
