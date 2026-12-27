"""The rows of a queued run, shared by Review, Run, and Summary."""

from __future__ import annotations

from dataclasses import dataclass

from wingbay.core.commands import WingetCommand
from wingbay.core.pin_commands import PinCommand
from wingbay.core.service import Proposal
from wingbay.models import PlanItem, Step
from wingbay.packages import Package
from wingbay.shared import CommandLine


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
            return CommandLine.join(PinCommand.remove(pin.package_id, pin.source))
        request = next(p for p in proposal.pins if p.package.id == self.package.id)
        return CommandLine.join(PinCommand.add(request.package, request.kind, request.version))
