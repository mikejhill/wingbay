"""Synthetic builders for tests. Every package name here is fictitious."""

from __future__ import annotations

from wingbay.core.ports import Progress
from wingbay.packages import Action, Package
from wingbay.planning import PlanItem, Route
from wingbay.planning.models import RouteDecision, RouteReason

ADMIN: RouteDecision = RouteDecision(Route.ADMIN, RouteReason.ELEVATION_REQUIRED)
USER: RouteDecision = RouteDecision(Route.USER, RouteReason.USER_SCOPE)


def package(  # noqa: PLR0913 - a test builder with readable defaults
    package_id: str = "Contoso.Widget",
    *,
    name: str | None = None,
    installed: str | None = "1.0.0",
    available: str | None = "2.0.0",
    source: str | None = "winget",
    pinned: bool = False,
) -> Package:
    """A synthetic package."""
    label = name or package_id.rsplit(".", maxsplit=1)[-1]
    return Package(package_id, label, installed, available, source, pinned)


def item(
    seq: int = 1,
    *,
    action: Action = Action.UPGRADE,
    pkg: Package | None = None,
    decision: RouteDecision = USER,
    target: str | None = "2.0.0",
) -> PlanItem:
    """A synthetic plan item."""
    return PlanItem(seq, action, pkg or package(f"Contoso.Item{seq}"), decision, target)


class ProgressLog:
    """Collects progress events."""

    def __init__(self) -> None:
        self.events: list[Progress] = []

    def __call__(self, progress: Progress) -> None:
        """Record one event."""
        self.events.append(progress)
