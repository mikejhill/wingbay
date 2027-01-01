"""A desktop that records what the TUI copies and opens."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from wingbay.tui.desktop import Desktop

if TYPE_CHECKING:
    from textual.app import App


class RecordingDesktop(Desktop):
    """Record copies and folder opens instead of touching the real desktop."""

    def __init__(self) -> None:
        self.copied: list[str] = []
        self.opened: list[str] = []

    @override
    def copy(self, app: App[object], text: str) -> None:
        self.copied.append(text)

    @override
    def open_folder(self, folder: str) -> bool:
        self.opened.append(folder)
        return True

    @override
    def reveal(self, path: str) -> bool:
        self.opened.append(path)
        return True
