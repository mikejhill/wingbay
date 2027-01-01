"""Log screen: one item's full log and WinGet's own log, after a run."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Final, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import Footer, RichLog, Static

from wingbay import labels
from wingbay.planning import PlanItem, WingetCommand
from wingbay.runs import ItemResult, ItemStatus, RunLog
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
        Binding("escape,enter,q", "back", "Back"),
    ]

    def __init__(
        self,
        item: PlanItem,
        result: ItemResult | None,
        item_log: str | None,
        log_path: str | None,
    ) -> None:
        super().__init__()
        self.item = item
        self.result = result
        self.item_log = item_log
        self.log_path = log_path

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
        """The item's run log lines (or its result), then WinGet's log and the installer's."""
        lines = self.item_lines(self.item_log, self.item.seq) if self.item_log is not None else None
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
        """Show the run log in its folder."""
        if self.log_path is None or not self.desktop.reveal(self.log_path):
            say(self.app, "This run's log is no longer there.", warning=True)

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

    @classmethod
    def item_lines(cls, path: str, seq: int) -> list[str] | None:
        """Return item ``seq``'s last lines of a run log, cleaned, or None when there are none."""
        text = cls._text(path)
        lines = [] if text is None else RunLog.item_lines(text, seq)
        return cls._shown("\n".join(lines)) if lines else None

    @classmethod
    def read(cls, path: str) -> list[str] | None:
        """Return a log file's last lines, cleaned for display, or None when missing."""
        text = cls._text(path)
        return None if text is None else cls._shown(text)

    @staticmethod
    def _text(path: str) -> str | None:
        """Return a log file's text, or None when it cannot be read."""
        try:
            return Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    @staticmethod
    def _shown(text: str) -> list[str]:
        """Return the end of ``text``, cleaned for display, as lines."""
        if len(text) > MAX_LOG_CHARS:
            text = "…" + text[-MAX_LOG_CHARS:]
        return DisplayText.clean(text, limit=MAX_LOG_CHARS + 1).splitlines()
