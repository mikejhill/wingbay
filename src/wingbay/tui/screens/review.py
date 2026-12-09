"""Review screen: every planned item with its route, before anything runs."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, Final, cast, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Static

from wingbay import labels
from wingbay.core.commands import WingetCommand
from wingbay.core.service import Proposal
from wingbay.exceptions import PlanError
from wingbay.models import DisplayText, PlanItem, Route
from wingbay.tui.screens.confirm import ConfirmUninstall
from wingbay.tui.widgets import PlanTable, TitleBar

if TYPE_CHECKING:
    from wingbay.tui.app import WingbayApp

COLUMNS: Final = (("#", "seq"), ("Action", "action"), ("Package", "package"),
                  ("Version", "version"), ("Route", "route"), ("Why", "why"))  # fmt: skip


class ReviewScreen(Screen[Proposal | None]):
    """Show the frozen plan; Enter runs it, Escape goes back."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "run", "Run", show=False),
        Binding("d", "demote", "Run as User"),
        Binding("u", "choose('user')", "Choose User"),
        Binding("a", "choose('admin')", "Choose Admin"),
        Binding("c", "copy_command", "Copy Command", show=False),
        Binding("escape", "back", "Back"),
    ]

    def __init__(self, proposal: Proposal, *, skipped: str = "") -> None:
        super().__init__()
        self.proposal = proposal
        # Which selected packages the chosen action leaves out, and why.
        self.skipped = skipped

    @property
    def wingbay(self) -> WingbayApp:
        """The application, typed."""
        return cast("WingbayApp", self.app)

    @override
    def compose(self) -> ComposeResult:
        """Lay out the summary, plan table, and hints."""
        yield TitleBar()
        yield Static("", id="review-summary")
        table = PlanTable(id="plan", zebra_stripes=True, flex={"package": 1, "why": 2})
        yield table
        yield Static("", id="review-notes")
        yield Static("", id="review-command")
        yield Footer()

    def on_mount(self) -> None:
        """Fill the table."""
        table = self.query_one("#plan", DataTable)
        for label, key in COLUMNS:
            table.add_column(label, key=key)
        self._redraw()
        table.focus()

    # Actions

    def action_back(self) -> None:
        """Return to the grid; nothing ran."""
        self.dismiss(None)

    def action_run(self) -> None:
        """Run the plan, after the uninstall confirmation when it removes packages."""
        plan = self.proposal.plan
        if plan.needs_choice:
            self.notify(
                f"Choose a route for {len(plan.needs_choice)} item(s): U for user, A for admin.",
                severity="warning",
            )
            return
        if plan.has_uninstall:
            names = [item.package.name for item in plan.uninstall_items]
            self.app.push_screen(ConfirmUninstall(names), self._confirmed)
            return
        self.dismiss(self.proposal)

    def action_demote(self) -> None:
        """Toggle the highlighted admin item to run as the user, or back."""
        item = self._highlighted()
        if item is None:
            return
        overrides = dict(self.proposal.overrides)
        if overrides.get(item.package.id) is Route.USER:
            del overrides[item.package.id]
        elif item.decision.is_admin and item.decision.can_promote:
            overrides[item.package.id] = Route.USER
        else:
            self.notify("Only admin items can be moved to the user route.", severity="warning")
            return
        self._revise(overrides)

    def action_copy_command(self) -> None:
        """Copy the highlighted item's plain winget command."""
        item = self._highlighted()
        if item is None:
            return
        command = WingetCommand.text(item)
        self.wingbay.desktop.copy(self.app, command)
        self.notify(f"Copied: {command}")

    @on(DataTable.RowHighlighted)
    def _row_highlighted(self, _event: DataTable.RowHighlighted) -> None:
        """Show the highlighted item's winget command."""
        self._show_command()

    def _show_command(self) -> None:
        item = self._highlighted()
        text = (
            "" if item is None else labels.REVIEW_COMMAND.format(command=WingetCommand.text(item))
        )
        self.query_one("#review-command", Static).update(text)

    def action_choose(self, route: str) -> None:
        """Pick a route for the highlighted item that has no elevation data."""
        item = self._highlighted()
        if item is None:
            return
        chosen = item.package.id in self.proposal.overrides
        if not item.decision.needs_choice and not chosen:
            self.notify("This item's route is already set; D moves admin items to user.")
            return
        overrides = dict(self.proposal.overrides)
        overrides[item.package.id] = Route(route)
        self._revise(overrides)

    # Internals

    def _confirmed(self, confirmed: bool | None) -> None:  # noqa: FBT001 - dismiss callback
        if confirmed is True:
            self.dismiss(self.proposal)
        else:
            self.notify("Nothing was uninstalled.")

    def _revise(self, overrides: dict[str, Route]) -> None:
        try:
            self.proposal = self.wingbay.service.revise(self.proposal, overrides)
        except PlanError as err:
            self.notify(str(err), severity="error")
            return
        self._redraw()

    def _redraw(self) -> None:
        plan = self.proposal.plan
        table = self.query_one("#plan", DataTable)
        row = table.cursor_row
        table.clear()
        for item in plan.items:
            table.add_row(*self._cells(item), key=str(item.seq))
        if plan.items:
            table.move_cursor(row=min(row, len(plan.items) - 1))
        counts = " · ".join(
            labels.SELECTION.format(count=len(items), action=action.label)
            for action, items in plan.by_action().items()
        )
        ready = self.proposal.broker_ready
        self.query_one("#review-summary", Static).update(
            labels.REVIEW_SUMMARY.format(
                items=labels.counted(len(plan), "Item"),
                counts=counts,
                prompts=self.proposal.expected_prompts,
                broker=labels.REVIEW_BROKER_READY if ready else labels.REVIEW_NO_BROKER,
            )
        )
        notes = [self.skipped] if self.skipped else []
        notes.extend(self.proposal.warnings)
        notes.extend(
            note
            for note in (self.proposal.blocked_note, self.proposal.broker_note)
            if note is not None
        )
        if plan.needs_choice:
            notes.append(
                f"{len(plan.needs_choice)} item(s) have no elevation data: "
                "press U (user) or A (admin) on each."
            )
        if plan.has_uninstall:
            notes.append("This plan uninstalls packages; you will be asked to confirm.")
        notes.append("Nothing has changed yet. Enter runs the plan; Escape goes back.")
        self.query_one("#review-notes", Static).update("\n".join(notes))
        self._show_command()

    @staticmethod
    def _cells(item: PlanItem) -> tuple[str, ...]:
        route = "choose" if item.decision.needs_choice else str(item.route)
        return (
            str(item.seq),
            item.action.label,
            DisplayText.cell(item.package.name),
            DisplayText.cell(item.target_version),
            labels.ROUTES[route],
            labels.sentence(str(item.decision.reason)),
        )

    def _highlighted(self) -> PlanItem | None:
        table = self.query_one("#plan", DataTable)
        if table.row_count == 0:
            return None
        items = self.proposal.plan.items
        index = table.cursor_row
        return items[index] if 0 <= index < len(items) else None

    @on(DataTable.RowSelected)
    def _row_selected(self, _event: DataTable.RowSelected) -> None:
        """Enter on a row runs the plan, as on the footer."""
        self.action_run()
