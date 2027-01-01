"""What to run again after a run, and what running again cannot fix."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Final

from wingbay.packages import Action
from wingbay.planning import PlanItem, Request
from wingbay.runs.core.models import ItemResult, RunSummary
from wingbay.shared import DisplayText, ExitCodes

DENIED: Final = "the publisher does not let WinGet upgrade it"
RESTART: Final = "restart Windows first"


@dataclass(frozen=True, slots=True)
class Retry:
    """The failed steps worth running again, and why the others are not."""

    requests: tuple[Request, ...] = ()
    # One sentence naming each step left out and why; empty when none is.
    left_out: str = ""

    @classmethod
    def of(cls, summary: RunSummary) -> Retry:
        """Sort the failed steps of ``summary``."""
        requests: list[Request] = []
        left: list[str] = []
        for item in summary.failed:
            result = summary.results[item.seq]
            why = cls.pointless(result)
            if why is None:
                again = cls.item(item, result)
                version = again.target_version if again.action is Action.UNINSTALL else None
                requests.append(Request(again.package, again.action, version))
            else:
                left.append(f"{DisplayText.cell(item.title, limit=60)} ({why})")
        return cls(tuple(requests), f"Not retried: {', '.join(left)}." if left else "")

    @staticmethod
    def pointless(result: ItemResult) -> str | None:
        """Why running the step again now would fail the same way, or None."""
        if result.exit_code is None:
            return None
        if ExitCodes.is_denied(result.exit_code):
            return DENIED
        if ExitCodes.unsigned(result.exit_code) == ExitCodes.REBOOT_FAILED:
            return RESTART
        return None

    @staticmethod
    def item(item: PlanItem, result: ItemResult) -> PlanItem:
        """The step that tries ``item`` again: an install when the old version is gone."""
        if not result.old_removed:
            return item
        package = replace(item.package, installed_version=None)
        return replace(item, action=Action.INSTALL, package=package, target_version=None)
