"""Small widgets shared by the screens."""

from __future__ import annotations

from typing import ClassVar

from textual.binding import Binding, BindingType
from textual.content import Content
from textual.widgets import DataTable, Static


class TitleBar(Static):
    """One fixed line with the app title and sub-title; no icon, not clickable."""

    DEFAULT_CSS = """
    TitleBar {
        dock: top;
        width: 100%;
        height: 1;
        content-align: center middle;
        text-wrap: nowrap;
        text-overflow: ellipsis;
        background: $panel;
        color: $foreground;
    }
    """

    def on_mount(self) -> None:
        """Follow the app's title and sub-title."""
        self.watch(self.app, "title", self._refresh_title)
        self.watch(self.app, "sub_title", self._refresh_title)

    def _refresh_title(self) -> None:
        self.update(self.text(self.app.title, self.app.sub_title))

    @staticmethod
    def text(title: str, sub_title: str) -> Content:
        """The bar's text: a bold title, then the sub-title when there is one."""
        content = Content.styled(title, "bold")
        if sub_title:
            content = Content.assemble(content, " — ", Content.styled(sub_title, "$text-muted"))
        return content


class PackageTable(DataTable[str]):
    """Package list: Enter opens Review."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("enter", "select_cursor", "Review")]


class PlanTable(DataTable[str]):
    """Plan list on Review: Enter runs the plan."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("enter", "select_cursor", "Run")]
