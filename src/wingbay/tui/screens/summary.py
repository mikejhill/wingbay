"""Summary screen: what happened, what failed, and whether to restart."""

from __future__ import annotations

from typing import ClassVar, Final, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import DataTable, Footer, RichLog, Static

from wingbay import labels, messages
from wingbay.core.commands import WingetCommand
from wingbay.core.planner import Request
from wingbay.models import ItemStatus, PinStepResult, PlanItem, RunSummary, Step
from wingbay.shared import DisplayText
from wingbay.tui.desktop import Desktop, desktop_of
from wingbay.tui.screens.log import LogScreen
from wingbay.tui.widgets import FitTable, TitleBar, say

COLUMNS: Final = (("Package", "package"), ("Action", "action"), ("Result", "result"))


class SummaryScreen(Screen[list[Request] | None]):
    """Show the run result; Enter opens an item's log, R retries failed items."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "show_log", "Log"),
        Binding("c", "copy_command", "Copy Command"),
        Binding("o", "open_folder", "Log Folder"),
        Binding("r", "retry", "Retry Failed"),
        Binding("escape", "done", "Done"),
    ]

    def __init__(self, summary: RunSummary) -> None:
        super().__init__()
        self.summary = summary

    @property
    def desktop(self) -> Desktop:
        """The desktop helpers the app carries."""
        return desktop_of(self.app)

    @override
    def compose(self) -> ComposeResult:
        """Lay out the headline, banners, and the item table."""
        yield TitleBar()
        yield Static("", id="summary-headline")
        yield Static("Restart Windows to finish some changes.", id="reboot-banner")
        yield Static("", id="summary-warnings")
        table = FitTable(id="summary-items", flex={"package": 1, "result": 2})
        yield table
        yield RichLog(id="summary-log", wrap=True, markup=False, max_lines=5000)
        yield Static("", id="summary-hint")
        yield Footer()

    def on_mount(self) -> None:
        """Fill in the result."""
        if not self.query("#summary-headline"):  # the app is closing
            return
        summary = self.summary
        done = summary.count(ItemStatus.SUCCEEDED)
        failed = summary.count(ItemStatus.FAILED)
        skipped = summary.count(ItemStatus.SKIPPED)
        if summary.all_succeeded:
            headline = messages.SUMMARY_ALL.format(items=labels.counted(done, "step"))
        else:
            headline = labels.SUMMARY_COUNTS.format(done=done, failed=failed, skipped=skipped)
            if summary.cancelled:
                headline += f"  {labels.SUMMARY_STOPPED}"
        self.query_one("#summary-headline", Static).update(headline)
        self.query_one("#reboot-banner", Static).display = summary.reboot_required
        warnings = self.query_one("#summary-warnings", Static)
        warnings.update("\n".join(DisplayText.clean(w) for w in summary.warnings))
        warnings.display = bool(summary.warnings)
        self._fill_log()
        self._fill_table()

    def _fill_table(self) -> None:
        """One row per step, in run order; the cursor starts on the first problem."""
        summary = self.summary
        table = self.query_one("#summary-items", DataTable)
        for label, key in COLUMNS:
            table.add_column(label, key=key)
        first_problem: int | None = None
        before = [r for r in summary.pin_results if r.step is Step.UNPIN]
        after = [r for r in summary.pin_results if r.step is Step.PIN]
        for result in before:
            first_problem = self._add_pin(table, result, first_problem)
        for row, item in enumerate(summary.plan.items, start=table.row_count):
            result = summary.results.get(item.seq)
            if result is None:
                text = labels.NOT_RUN
            else:
                text = labels.ITEM_STATUS[result.status.value]
                if result.message:
                    text += f": {DisplayText.cell(result.message, limit=100)}"
            if result is not None and result.status is not ItemStatus.SUCCEEDED:
                first_problem = row if first_problem is None else first_problem
            if result is not None and result.reboot_required:
                text += f" · {labels.RESTART_NEEDED}"
            table.add_row(
                DisplayText.cell(item.package.name), item.action.label, text, key=str(item.seq)
            )
        for result in after:
            first_problem = self._add_pin(table, result, first_problem)
        if first_problem is not None:
            table.move_cursor(row=first_problem)
        table.focus()

    @staticmethod
    def _add_pin(table: DataTable[str], result: PinStepResult, first: int | None) -> int | None:
        """Add a pin change's row; return the first row that did not succeed."""
        text = labels.ITEM_STATUS[result.status.value]
        if result.message:
            text += f": {DisplayText.cell(result.message, limit=100)}"
        elif result.detail:
            text += f": {DisplayText.cell(result.detail, limit=60)}"
        row = table.row_count
        table.add_row(
            DisplayText.cell(result.package.name),
            result.step.label,
            text,
            key=f"{result.step.value}:{result.package.id}",
        )
        if first is None and result.status is not ItemStatus.SUCCEEDED:
            return row
        return first

    def _fill_log(self) -> None:
        """Show the whole run log, as the Run screen showed it, and the hint below it."""
        summary = self.summary
        log = self.query_one("#summary-log", RichLog)
        log.border_title = labels.RUN_LOG
        for line in summary.transcript:
            log.write(line)
        log.display = bool(summary.transcript)
        hint = "Enter shows the highlighted item's full log · C copies its WinGet command"
        if summary.transcript:
            hint += " · Tab moves to the run log"
        if summary.log_dir is not None:
            hint += f"\nLogs: {summary.log_dir}  (O opens the folder)"
        self.query_one("#summary-hint", Static).update(hint)

    # Actions

    def action_show_log(self) -> None:
        """Open the highlighted item's full log."""
        item = self._highlighted()
        if item is None:
            if self._highlighted_pin() is not None:
                say(self.app, "Pin changes keep no log; the run log above shows them.")
            return
        summary = self.summary
        self.app.push_screen(
            LogScreen(
                item,
                summary.results.get(item.seq),
                summary.item_logs.get(item.seq),
                summary.log_dir,
            )
        )

    def action_copy_command(self) -> None:
        """Copy the highlighted row's plain winget command."""
        item = self._highlighted()
        pin = self._highlighted_pin()
        if item is None and pin is None:
            return
        command = WingetCommand.text(item) if item is not None else pin.command if pin else ""
        self.desktop.copy(self.app, command)
        say(self.app, f"Copied: {command}")

    def action_open_folder(self) -> None:
        """Open this run's log folder."""
        folder = self.summary.log_dir
        if folder is None or not self.desktop.open_folder(folder):
            say(self.app, "This run kept no log folder.", warning=True)

    def action_retry(self) -> None:
        """Plan the failed package actions again; failed pin changes can be queued again."""
        failed = self.summary.failed
        if not failed:
            say(self.app, "Nothing failed.")
            return
        self.dismiss([Request(item.package, item.action) for item in failed])

    def action_done(self) -> None:
        """Back to the grid."""
        self.dismiss(None)

    @on(DataTable.RowSelected)
    def _row_selected(self, _event: DataTable.RowSelected) -> None:
        """Enter on a row opens its log."""
        self.action_show_log()

    def _highlighted(self) -> PlanItem | None:
        table = self.query_one("#summary-items", DataTable)
        if table.row_count == 0:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        return next((i for i in self.summary.plan.items if str(i.seq) == key), None)

    def _highlighted_pin(self) -> PinStepResult | None:
        table = self.query_one("#summary-items", DataTable)
        if table.row_count == 0:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        return next(
            (r for r in self.summary.pin_results if f"{r.step.value}:{r.package.id}" == key), None
        )
