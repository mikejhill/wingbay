"""Uninstall confirmation: the safe answer is the default."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar, Final, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, SelectionList, Static
from textual.widgets.selection_list import Selection

from wingbay import labels, messages
from wingbay.shared import DisplayText
from wingbay.tui.screens.dialog import ButtonDialog

SHOWN_NAMES: Final = 8


@dataclass(frozen=True, slots=True)
class InstalledVersions:
    """A package to uninstall that has several versions installed."""

    package_id: str
    name: str
    versions: tuple[str, ...]


class VersionList(SelectionList[tuple[str, str]], inherit_bindings=False):
    """The installed versions to choose from, as (package id, version) pairs.

    Left and Right go to the buttons, as everywhere in a dialog (UX-47); the
    list would otherwise take them to scroll sideways. ``x`` chooses, as on the grid;
    Textual's own Space and Enter for it are left out (ADR-0039).
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("x", "select", "Choose", show=False),
        Binding("down", "cursor_down", "Next Version", show=False),
        Binding("up", "cursor_up", "Previous Version", show=False),
        Binding("home", "first", "First Version", show=False),
        Binding("end", "last", "Last Version", show=False),
        Binding("right", "screen.move_button(1)", "Next Button", show=False),
        Binding("left", "screen.move_button(-1)", "Previous Button", show=False),
    ]


class ConfirmUninstall(ModalScreen[dict[str, tuple[str, ...]] | None], ButtonDialog):
    """Ask before removing packages, and which versions of a package that has several.

    Focus starts on "No", or on the versions when there are any to choose; none is
    chosen at first. Enter on No and Escape answer No. Only a click on "Yes,
    Uninstall", or moving to it and pressing Enter, proceeds (ADR-0034), and only once
    every package in the list has a version chosen (ADR-0038).

    Yes closes with the chosen versions by package id, No with None.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "keep", "Keep Them"),
        Binding("n", "keep", "No", show=False),
    ]

    def __init__(self, names: list[str], several: Sequence[InstalledVersions] = ()) -> None:
        super().__init__()
        # Packages that are removed whole; the ones in ``several`` are not among them.
        self.names = names
        self.several = tuple(several)

    @override
    def compose(self) -> ComposeResult:
        """Lay out the warning, the versions to choose from, and the two answers."""
        count = len(self.names)
        shown = [f"  • {DisplayText.cell(name, limit=60)}" for name in self.names[:SHOWN_NAMES]]
        if count > SHOWN_NAMES:
            shown.append(f"  … and {count - SHOWN_NAMES} more")
        total = count + len(self.several)
        with Vertical(id="confirm-dialog"):
            yield Static(
                labels.UNINSTALL_TITLE.format(packages=labels.counted(total, "Package")),
                id="confirm-banner",
            )
            if shown:
                yield Static("\n".join(shown), id="confirm-names")
            if self.several:
                yield Static(messages.CHOOSE_VERSIONS, id="confirm-versions-hint")
                yield VersionList(*self._options(), id="confirm-versions")
                yield Static("", id="confirm-error")
            yield Static("This removes the programs from this PC.", id="confirm-detail")
            with Horizontal(id="confirm-buttons"):
                yield Button(labels.KEEP_PACKAGES, id="no", variant="primary")
                yield Button(labels.CONFIRM_UNINSTALL, id="yes", variant="error")

    def on_mount(self) -> None:
        """Start on the versions to choose, or else on the safe answer."""
        if self.several:
            self.query_one("#confirm-error", Static).display = False
            self.query_one(VersionList).focus()
            return
        self.query_one("#no", Button).focus()

    def action_keep(self) -> None:
        """Close without removing anything."""
        self.dismiss(None)

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        if event.button.id != "yes":
            self.dismiss(None)
            return
        chosen = self._chosen()
        missing = [p.name for p in self.several if not chosen[p.package_id]]
        if missing:
            error = self.query_one("#confirm-error", Static)
            name = DisplayText.cell(missing[0], limit=40)
            error.update(messages.NO_VERSION_CHOSEN.format(name=name))
            error.display = True
            self.query_one(VersionList).focus()
            return
        self.dismiss(chosen)

    def _options(self) -> list[Selection[tuple[str, str]]]:
        """One unchecked line per installed version."""
        return [
            Selection(
                DisplayText.cell(f"{package.name} {version}", limit=100),
                (package.package_id, version),
            )
            for package in self.several
            for version in package.versions
        ]

    def _chosen(self) -> dict[str, tuple[str, ...]]:
        """The checked versions of each package that has several."""
        if not self.several:
            return {}
        checked = set(self.query_one(VersionList).selected)
        return {
            p.package_id: tuple(v for v in p.versions if (p.package_id, v) in checked)
            for p in self.several
        }
