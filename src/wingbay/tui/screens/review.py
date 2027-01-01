"""Review screen: every queued change in run order with its route, before anything runs."""

from __future__ import annotations

from dataclasses import replace
from typing import ClassVar, Final, cast, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Static

from wingbay import labels, messages
from wingbay.planning import RUN_ORDER, PlanItem, Route, Step
from wingbay.runs import BrokerState, Proposal
from wingbay.shared import DisplayText
from wingbay.tui.host import AppHost
from wingbay.tui.screens.broker import BrokerDialog
from wingbay.tui.screens.confirm import ConfirmUninstall, InstalledVersions
from wingbay.tui.screens.notice import NoticeDialog
from wingbay.tui.screens.risk import RiskDialog
from wingbay.tui.steps import ReviewRow
from wingbay.tui.widgets import PlanTable, TitleBar, say

COLUMNS: Final = (("#", "seq"), ("Action", "action"), ("Package", "package"),
                  ("Version", "version"), ("Route", "route"), ("Why", "why"))  # fmt: skip

BROKER: Final = {
    BrokerState.READY: labels.REVIEW_BROKER_READY,
    BrokerState.NOT_INSTALLED: labels.REVIEW_NO_BROKER,
    BrokerState.HASH_MISMATCH: labels.REVIEW_BROKER_OUTDATED,
    BrokerState.UNSUPPORTED: labels.REVIEW_NO_BROKER,
}
# The Why cell of a pin change.
UNPIN_WHY: Final = "Removes the {detail} pin before the other steps"
PIN_WHY: Final = "Pins as {detail} after the package's other steps"


class ReviewScreen(Screen[Proposal | None]):
    """Show the queue in run order; Enter runs it, Escape goes back with the queue kept."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "run", "Run All", show=False),
        Binding("u", "route('user')", "Run as User"),
        Binding("a", "route('admin')", "Run as Admin"),
        Binding("d", "default_route", "Default Route"),
        Binding("c", "copy_command", "Copy Command"),
        Binding("escape,q", "back", "Back"),
    ]

    def __init__(self, proposal: Proposal, *, skipped: str = "") -> None:
        super().__init__()
        self.proposal = proposal
        # Which selected packages the chosen action leaves out, and why.
        self.skipped = skipped

    @property
    def wingbay(self) -> AppHost:
        """The application, typed."""
        return cast("AppHost", self.app)

    @override
    def compose(self) -> ComposeResult:
        """Lay out the summary, plan table, and hints."""
        yield TitleBar()
        yield Static("", id="review-summary")
        table = PlanTable(id="plan", zebra_stripes=True, flex={"package": 1, "why": 2})
        yield table
        yield Static("", id="review-warning")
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
        """Run the plan once the notice, risky settings, the broker, and uninstalls are accepted."""
        plan = self.proposal.plan
        if plan.needs_choice:
            say(
                self.app,
                f"Choose a route for {len(plan.needs_choice)} item(s): u for user, a for admin.",
                warning=True,
            )
            return
        if self.wingbay.service.needs_notice():
            self.app.push_screen(NoticeDialog(), self._notice_answered)
            return
        self._check_risks()

    def _notice_answered(self, go_on: bool | None) -> None:  # noqa: FBT001 - dismiss callback
        if go_on is not True:
            return
        if not self.wingbay.service.accept_notice():
            self.notify(messages.NOTICE_NOT_SAVED, severity="warning")
        self._check_risks()

    def _check_risks(self) -> None:
        """Explain risky WinGet settings first, then the broker and uninstalls."""
        if self.proposal.risks:
            self.app.push_screen(RiskDialog(self.proposal.risks), self._risks_answered)
            return
        self._check_broker()

    def _risks_answered(self, go_on: bool | None) -> None:  # noqa: FBT001 - dismiss callback
        if go_on is not True:
            return
        if not self.wingbay.service.acknowledge(self.proposal.risks):
            self.notify(messages.RISK_NOT_SAVED, severity="warning")
        self.proposal = replace(self.proposal, risks=())
        self._check_broker()

    def _check_broker(self) -> None:
        """Ask before running without a broker the user installed, then about uninstalls."""
        problem = self.proposal.broker_problem
        if problem is not None and self.proposal.needs_fallback:
            dialog = BrokerDialog(problem, self.proposal.expected_prompts)
            self.app.push_screen(dialog, self._broker_answered)
            return
        self._confirm_uninstalls()

    def _broker_answered(self, go_on: bool | None) -> None:  # noqa: FBT001 - dismiss callback
        if go_on is True:
            self._confirm_uninstalls()

    def _confirm_uninstalls(self) -> None:
        """Ask before removing packages, then run."""
        plan = self.proposal.plan
        if plan.has_uninstall:
            several = self.proposal.several
            # Packages with several versions are listed by version instead.
            names = [i.title for i in plan.uninstall_items if i.package.id not in several]
            choices = [
                InstalledVersions(i.package.id, i.package.name, several[i.package.id])
                for i in plan.uninstall_items
                if i.package.id in several
            ]
            self.app.push_screen(ConfirmUninstall(names, choices), self._confirmed)
            return
        self.dismiss(self.proposal)

    def action_route(self, route: str) -> None:
        """Run the highlighted item as the user or as administrator."""
        item = self._highlighted_item()
        if item is None:
            return
        wanted = Route(route)
        if item.route is wanted and not item.decision.needs_choice:
            say(self.app, f"This already runs as {labels.ROUTES[route].lower()}.")
            return
        others = {k: v for k, v in self.proposal.overrides.items() if k != item.package.id}
        # The default route needs no override; the other one does.
        for overrides in (others, {**others, item.package.id: wanted}):
            revised = self._revised(overrides)
            found = next((i for i in revised.plan.items if i.package.id == item.package.id), None)
            if found is not None and found.route is wanted and not found.decision.needs_choice:
                self._show(revised)
                return
        say(
            self.app,
            f"This can only run as {labels.ROUTES[item.route.value].lower()}: "
            f"{item.decision.reason}.",
            warning=True,
        )

    def action_default_route(self) -> None:
        """Forget the route the user chose for the highlighted item."""
        item = self._highlighted_item()
        if item is None:
            return
        overrides = dict(self.proposal.overrides)
        if overrides.pop(item.package.id, None) is None:
            say(self.app, "This already uses its default route.")
            return
        self._show(self._revised(overrides))

    def action_copy_command(self) -> None:
        """Copy the highlighted row's plain winget command."""
        row = self._highlighted()
        if row is None:
            return
        command = row.command(self.proposal)
        self.wingbay.desktop.copy(self.app, command)
        say(self.app, f"Copied: {command}")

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

    # Internals

    def _confirmed(self, chosen: dict[str, tuple[str, ...]] | None) -> None:
        """Run with the chosen versions; None keeps every package."""
        if chosen is not None:
            self.dismiss(self.wingbay.service.choose_versions(self.proposal, chosen))
        else:
            say(self.app, "Nothing was uninstalled.")

    def _revised(self, overrides: dict[str, Route]) -> Proposal:
        return self.wingbay.service.revise(self.proposal, overrides)

    def _show(self, proposal: Proposal) -> None:
        self.proposal = proposal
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
        self.query_one("#review-summary", Static).update(
            labels.REVIEW_SUMMARY.format(
                items=labels.counted(len(rows), "Step"),
                counts=counts,
                prompts=self.proposal.expected_prompts,
                broker=self._broker_label(),
            )
        )
        problem = self.proposal.broker_problem if self.proposal.needs_fallback else None
        warning = self.query_one("#review-warning", Static)
        warning.display = problem is not None
        if problem is not None:
            warning.update(messages.BROKER_PROBLEM.format(reason=problem.reason))
        notes = [self.skipped] if self.skipped else []
        notes.extend(self.proposal.warnings)
        notes.extend(self.proposal.notes)
        if plan.needs_choice:
            notes.append(
                f"{len(plan.needs_choice)} item(s) have no elevation data: "
                "press u (user) or a (admin) on each."
            )
        if self.proposal.risks:
            names = ", ".join(risk.name for risk in self.proposal.risks)
            notes.append(messages.RISK_REVIEW.format(names=names))
        if plan.has_uninstall:
            notes.append("Uninstalls ask for confirmation first.")
        if self.proposal.unpins or self.proposal.pins:
            notes.append("Steps run as unpins, uninstalls, installs, upgrades, then pins.")
        notes.append("Nothing has changed yet.")
        self.query_one("#review-notes", Static).update("\n".join(notes))
        self._show_command()

    def _broker_label(self) -> str:
        """The broker's state."""
        return BROKER[self.proposal.broker]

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
            labels.sentence(item.why),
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
            say(self.app, "Pins and unpins always run as you, with no UAC prompt.")
        return row.item

    @on(DataTable.RowSelected)
    def _row_selected(self, _event: DataTable.RowSelected) -> None:
        """Enter on a row runs the plan, as on the footer."""
        self.action_run()
