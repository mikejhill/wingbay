"""Log screen: one item's full log and WinGet's own log, after a run."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Final, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import Footer, RichLog, Static

from wingbay import labels
from wingbay.core.commands import WingetCommand
from wingbay.models import ItemResult, ItemStatus, PlanItem
from wingbay.shared import DisplayText, ExitCodes
from wingbay.tui.desktop import Desktop, desktop_of
from wingbay.tui.widgets import TitleBar, say

# WinGet logs can be large; show the end, where the failure is.
MAX_LOG_CHARS: Final = 200_000


class LogScreen(Screen[None]):
    """Show what happened to one item: Wingbay's log, then WinGet's log."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("c", "copy_command", "Copy Command"),
        Binding("o", "open_folder", "Log Folder"),
        Binding("escape,enter", "back", "Back"),
    ]

    def __init__(
        self,
        item: PlanItem,
        result: ItemResult | None,
        item_log: str | None,
        log_dir: str | None,
    ) -> None:
        super().__init__()
        self.item = item
        self.result = result
        self.item_log = item_log
        self.log_dir = log_dir

    @property
    def desktop(self) -> Desktop:
        """The desktop helpers the app carries."""
        return desktop_of(self.app)

    @property
    def command(self) -> str:
        """The plain winget command for this item."""
        return WingetCommand.text(self.item)

    @override
    def compose(self) -> ComposeResult:
        """Lay out the title, the command, and the log."""
        yield TitleBar()
        yield Static("", id="log-title")
        yield Static("", id="log-command")
        yield RichLog(id="log-text", wrap=True, markup=False, max_lines=20_000)
        yield Footer()

    def on_mount(self) -> None:
        """Fill in the log."""
        item = self.item
        self.query_one("#log-title", Static).update(
            f"{item.action.label} {DisplayText.cell(item.package.name)} ({item.package.id})"
        )
        self.query_one("#log-command", Static).update(f"$ {self.command}")
        text = self.query_one("#log-text", RichLog)
        for line in self.lines():
            text.write(line)
        text.focus()

    def lines(self) -> list[str]:
        """Every line to show: the item log (or the result), then WinGet's and the installer's."""
        lines = self.read(self.item_log) if self.item_log is not None else None
        if lines is None:
            lines = self._from_result()
        result = self.result
        if result is None or not result.status.is_final or result.status is ItemStatus.SKIPPED:
            return lines
        lines += ["", "--- WinGet Log ---"]
        winget = self.read(result.winget_log) if result.winget_log is not None else None
        if winget is None:
            lines.append("(No WinGet log was found for this item.)")
        else:
            lines += [f"{result.winget_log}", *winget]
        installer = self.read(result.installer_log) if result.installer_log is not None else None
        if installer is not None:
            lines += ["", "--- Installer Log ---", f"{result.installer_log}", *installer]
        return lines

    def action_copy_command(self) -> None:
        """Copy the plain winget command."""
        self.desktop.copy(self.app, self.command)
        say(self.app, f"Copied: {self.command}")

    def action_open_folder(self) -> None:
        """Open the run's log folder."""
        if self.log_dir is None or not self.desktop.open_folder(self.log_dir):
            say(self.app, "This run kept no log folder.", warning=True)

    def action_back(self) -> None:
        """Back to the summary."""
        self.dismiss(None)

    def _from_result(self) -> list[str]:
        result = self.result
        if result is None:
            return ["Not run."]
        lines = [f"Result: {labels.ITEM_STATUS[result.status.value]}"]
        if result.message:
            lines.append(f"Detail: {DisplayText.clean(result.message)}")
        if result.exit_code is not None:
            lines.append(f"Code: {ExitCodes.describe(result.exit_code)}")
            if (meaning := ExitCodes.explain(result.exit_code)) is not None:
                lines.append(f"Meaning: {meaning}")
        if result.output:
            lines += ["", "Output:", *DisplayText.clean(result.output).splitlines()]
        return lines

    @staticmethod
    def read(path: str) -> list[str] | None:
        """Return a log file's last lines, cleaned for display, or None when missing."""
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        if len(text) > MAX_LOG_CHARS:
            text = "…" + text[-MAX_LOG_CHARS:]
        return DisplayText.clean(text, limit=MAX_LOG_CHARS + 1).splitlines()
