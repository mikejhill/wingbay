"""Review screen: every queued change in run order with its route, before anything runs."""

from __future__ import annotations

from dataclasses import dataclass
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
from wingbay.models import RUN_ORDER, DisplayText, Package, PlanItem, Route, Step
from wingbay.tui.screens.confirm import ConfirmUninstall
from wingbay.tui.widgets import PlanTable, TitleBar

if TYPE_CHECKING:
    from wingbay.tui.app import WingbayApp

COLUMNS: Final = (("#", "seq"), ("Action", "action"), ("Package", "package"),
                  ("Version", "version"), ("Route", "route"), ("Why", "why"))  # fmt: skip


# The Why cell of a pin change.
UNPIN_WHY: Final = "Removes the {detail} pin before the other steps"
PIN_WHY: Final = "Pins as {detail} after the package's other steps"


@dataclass(frozen=True, slots=True)
class ReviewRow:
    """One row of Review: a plan item, or a pin change around the plan."""

    step: Step
    package: Package
    item: PlanItem | None = None
    detail: str = ""

    @classmethod
    def all(cls, proposal: Proposal) -> list[ReviewRow]:
        """Every step of ``proposal`` in run order: unpins, plan items, then pins."""
        names = {r.package.id: r.package for r in proposal.requests}
        rows: list[ReviewRow] = [
            cls(
                Step.UNPIN,
                names.get(pin.package_id)
                or Package(pin.package_id, pin.package_id, source=pin.source, pinned=True),
                detail=f"{pin.kind.label} {pin.version}".strip(),
            )
            for pin in proposal.unpins
        ]
        rows += [cls(Step.of(item.action), item.package, item) for item in proposal.plan.items]
        rows += [cls(Step.PIN, pin.package, detail=pin.detail) for pin in proposal.pins]
        return rows

    def command(self, proposal: Proposal) -> str:
        """The plain ``winget`` command for this row."""
        if self.item is not None:
            return WingetCommand.text(self.item)
        if self.step is Step.UNPIN:
            pin = next(p for p in proposal.unpins if p.package_id == self.package.id)
            return WingetCommand.join(WingetCommand.pin_remove(pin.package_id, pin.source))
        request = next(p for p in proposal.pins if p.package.id == self.package.id)
        return WingetCommand.join(
            WingetCommand.pin_add(request.package, request.kind, request.version)
        )


class ReviewScreen(Screen[Proposal | None]):
    """Show the queue in run order; Enter runs it, Escape goes back with the queue kept."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "run", "Run All", show=False),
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
        """Return to the grid; nothing ran and the queue is kept."""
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
        item = self._highlighted_item()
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
        """Copy the highlighted row's plain winget command."""
        row = self._highlighted()
        if row is None:
            return
        command = row.command(self.proposal)
        self.wingbay.desktop.copy(self.app, command)
        self.notify(f"Copied: {command}")

    @on(DataTable.RowHighlighted)
    def _row_highlighted(self, _event: DataTable.RowHighlighted) -> None:
        """Show the highlighted item's winget command."""
        self._show_command()

    def _show_command(self) -> None:
        row = self._highlighted()
        text = (
            "" if row is None else labels.REVIEW_COMMAND.format(command=row.command(self.proposal))
        )
        self.query_one("#review-command", Static).update(text)

    def action_choose(self, route: str) -> None:
        """Pick a route for the highlighted item that has no elevation data."""
        item = self._highlighted_item()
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
        rows = ReviewRow.all(self.proposal)
        for number, entry in enumerate(rows, start=1):
            table.add_row(*self._cells(number, entry), key=str(number))
        if rows:
            table.move_cursor(row=min(row, len(rows) - 1))
        steps = [entry.step for entry in rows]
        counts = " · ".join(
            labels.SELECTION.format(count=steps.count(step), action=step.label)
            for step in RUN_ORDER
            if step in steps
        )
        ready = self.proposal.broker_ready
        self.query_one("#review-summary", Static).update(
            labels.REVIEW_SUMMARY.format(
                items=labels.counted(len(rows), "Step"),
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
        if self.proposal.unpins or self.proposal.pins:
            notes.append(
                "Steps run in this order: unpins, uninstalls, installs, upgrades, then pins."
            )
        notes.append(
            "Nothing has changed yet. Enter runs every step; Escape goes back with the queue kept."
        )
        self.query_one("#review-notes", Static).update("\n".join(notes))
        self._show_command()

    @staticmethod
    def _cells(number: int, row: ReviewRow) -> tuple[str, ...]:
        item = row.item
        name = DisplayText.cell(row.package.name)
        if item is None:
            template = UNPIN_WHY if row.step is Step.UNPIN else PIN_WHY
            why = template.format(detail=DisplayText.cell(row.detail, limit=60))
            return (str(number), row.step.label, name, "", labels.PIN_ROUTE, why)
        route = "choose" if item.decision.needs_choice else str(item.route)
        return (
            str(number),
            item.action.label,
            name,
            DisplayText.cell(item.target_version),
            labels.ROUTES[route],
            labels.sentence(str(item.decision.reason)),
        )

    def _highlighted(self) -> ReviewRow | None:
        table = self.query_one("#plan", DataTable)
        if table.row_count == 0:
            return None
        rows = ReviewRow.all(self.proposal)
        index = table.cursor_row
        return rows[index] if 0 <= index < len(rows) else None

    def _highlighted_item(self) -> PlanItem | None:
        """The highlighted plan item; pin changes always run as the user."""
        row = self._highlighted()
        if row is None:
            return None
        if row.item is None:
            self.notify("Pins and unpins always run as you, with no UAC prompt.")
        return row.item

    @on(DataTable.RowSelected)
    def _row_selected(self, _event: DataTable.RowSelected) -> None:
        """Enter on a row runs the plan, as on the footer."""
        self.action_run()
