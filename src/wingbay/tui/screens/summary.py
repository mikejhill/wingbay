"""Summary screen: what happened, what failed, and whether to restart."""

from __future__ import annotations

from typing import ClassVar, Final, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Header, Static

from wingbay.core.planner import Request
from wingbay.models import DisplayText, ItemStatus, RunSummary

COLUMNS: Final = (("Package", "package"), ("Action", "action"), ("Result", "result"))


class SummaryScreen(Screen[list[Request] | None]):
    """Show the run result; R retries failed items."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("r", "retry", "Retry failed"),
        Binding("enter,escape", "done", "Done"),
    ]

    def __init__(self, summary: RunSummary) -> None:
        super().__init__()
        self.summary = summary

    @override
    def compose(self) -> ComposeResult:
        """Lay out the headline, banners, and the failure table."""
        yield Header()
        yield Static("", id="summary-headline")
        yield Static("Restart Windows to finish some changes.", id="reboot-banner")
        yield Static("", id="summary-warnings")
        table: DataTable[str] = DataTable(id="summary-items", cursor_type="row")
        yield table
        yield Footer()

    def on_mount(self) -> None:
        """Fill in the result."""
        summary = self.summary
        done = summary.count(ItemStatus.SUCCEEDED)
        failed = summary.count(ItemStatus.FAILED)
        skipped = summary.count(ItemStatus.SKIPPED)
        if summary.all_succeeded:
            headline = f"All {done} items succeeded."
        else:
            headline = f"{done} succeeded · {failed} failed · {skipped} skipped"
            if summary.cancelled:
                headline += "  (stopped early)"
        self.query_one("#summary-headline", Static).update(headline)
        self.query_one("#reboot-banner", Static).display = summary.reboot_required
        warnings = self.query_one("#summary-warnings", Static)
        warnings.update("\n".join(DisplayText.clean(w) for w in summary.warnings))
        warnings.display = bool(summary.warnings)
        table = self.query_one("#summary-items", DataTable)
        for label, key in COLUMNS:
            table.add_column(label, key=key)
        for item in summary.plan.items:
            result = summary.results.get(item.seq)
            if result is None or (result.status is ItemStatus.SUCCEEDED and not result.message):
                text = "done" if result is not None else "not run"
            else:
                text = f"{result.status}: {DisplayText.cell(result.message, limit=100)}"
            if result is not None and result.reboot_required:
                text += " · restart needed"
            table.add_row(
                DisplayText.cell(item.package.name), str(item.action), text, key=str(item.seq)
            )
        table.focus()

    def action_retry(self) -> None:
        """Plan the failed items again."""
        failed = self.summary.failed
        if not failed:
            self.notify("Nothing failed.")
            return
        self.dismiss([Request(item.package, item.action) for item in failed])

    def action_done(self) -> None:
        """Back to the lists."""
        self.dismiss(None)
