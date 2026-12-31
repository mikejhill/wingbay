"""Upgrades a publisher does not let WinGet run, remembered from the history (ADR-0030)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace

from wingbay.history import HistoryEntry
from wingbay.packages import Action
from wingbay.planning import Plan, PlanItem, Route, RouteDecision, RouteReason
from wingbay.runs.core.models import ItemStatus
from wingbay.shared import ExitCodes

DENIED_BEFORE = "WinGet was not allowed to upgrade it last time; if that repeats, pin it (p)"


@dataclass(frozen=True, slots=True)
class UpgradeDenials:
    """The version WinGet last refused to upgrade each package to, by casefolded id.

    WinGet says so only when the upgrade runs: neither ``winget show`` nor its
    COM API tells beforehand.
    """

    versions: Mapping[str, str | None] = field(default_factory=dict[str, str | None])

    @classmethod
    def of(cls, entries: Iterable[HistoryEntry]) -> UpgradeDenials:
        """Read ``entries``, oldest first; a later success clears a package."""
        versions: dict[str, str | None] = {}
        for entry in entries:
            key = entry.package_id.casefold()
            if entry.status == ItemStatus.SUCCEEDED.name.lower():
                versions.pop(key, None)
            elif entry.action == Action.UPGRADE.value and ExitCodes.is_denied(entry.exit_code):
                versions[key] = entry.to_version
        return cls(versions)

    def applied(self, plan: Plan) -> Plan:
        """``plan`` with each upgrade refused before marked.

        The same version is skipped. A newer one runs, because its manifest may
        allow it, and Review says what happened last time.
        """
        return Plan(tuple(self._marked(item) for item in plan.items))

    def _marked(self, item: PlanItem) -> PlanItem:
        key = item.package.id.casefold()
        if item.action is not Action.UPGRADE or item.decision.blocked or key not in self.versions:
            return item
        if self.versions[key] == item.target_version:
            decision = RouteDecision(
                Route.USER, RouteReason.UPGRADE_DENIED, can_promote=False, blocked=True
            )
            return replace(item, decision=decision)
        note = DENIED_BEFORE if item.note is None else f"{item.note}; {DENIED_BEFORE}"
        return replace(item, note=note)
