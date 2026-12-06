"""Tables whose Enter key is labeled for the screen they sit on."""

from __future__ import annotations

from typing import ClassVar

from textual.binding import Binding, BindingType
from textual.widgets import DataTable


class PackageTable(DataTable[str]):
    """Package list: Enter opens Review."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("enter", "select_cursor", "Review")]


class PlanTable(DataTable[str]):
    """Plan list on Review: Enter runs the plan."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("enter", "select_cursor", "Run")]
