"""Confirm with WinGet what a step left installed, instead of trusting its reported result."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Final

from wingbay.packages import Action, CatalogError, PackageCatalog, WinGetVersion
from wingbay.planning import PlanItem
from wingbay.runs.core.models import CancelToken, ItemResult, ItemStatus, Progress, ProgressSink
from wingbay.runs.core.ports import InstalledState
from wingbay.shared import DisplayText

logger = logging.getLogger(__name__)

STILL_INSTALLED: Final = "{name} is still installed"
NOT_INSTALLED: Final = "{name} is not listed as installed"
OLD_VERSION: Final = "{name} is still at version {version}"
CONFIRMING: Final = "Waiting for WinGet to confirm the {action}: {problem}"
UNCONFIRMED: Final = "WinGet reported success, but {problem}; its {program} {why}"
OLD_REMOVED: Final = "the old version was removed and the new one is not installed"
# The program each action runs, and why WinGet may not see its result.
PROGRAMS: Final = {
    Action.UNINSTALL: ("uninstaller", "may still be running or was cancelled"),
    Action.INSTALL: (
        "installer",
        "may still be running, was cancelled, or does not register the program with Windows",
    ),
    Action.UPGRADE: (
        "installer",
        "may still be running, was cancelled, or does not update the version Windows shows",
    ),
}
POLL_SECONDS: Final = 2.0
# Long enough to click through an uninstaller's own window.
WAIT_SECONDS: Final = 120.0
# While waiting, say so again this often.
NOTE_SECONDS: Final = 30.0


@dataclass(frozen=True, slots=True)
class InstalledCheck:
    """What WinGet lists now, compared with what a step should have left."""

    state: InstalledState
    # Reads installed versions; None checks only whether an upgraded package is listed.
    catalog: PackageCatalog | None = None

    def problem(self, item: PlanItem) -> str | None:
        """What is not as ``item`` should have left it; None when it is, or WinGet cannot say."""
        name = DisplayText.cell(item.package.name, limit=60)
        if item.action is Action.UPGRADE and self.catalog is not None:
            return self._version_problem(self.catalog, item, name)
        if item.action is Action.UNINSTALL and item.target_version is not None:
            # Another version of the package may stay, so only this one must be gone.
            versions = self.state.versions(item.package.id, item.scope)
            installed = None if versions is None else item.target_version in versions
            name = DisplayText.cell(item.title, limit=100)
        else:
            installed = self.state.is_installed(item.package.id)
        if installed is None:
            logger.info("Cannot confirm the %s of %s", item.action, item.package.id)
            return None
        if installed is (item.action is not Action.UNINSTALL):
            return None
        return (STILL_INSTALLED if installed else NOT_INSTALLED).format(name=name)

    @classmethod
    def _version_problem(cls, catalog: PackageCatalog, item: PlanItem, name: str) -> str | None:
        """Why an upgrade is not confirmed by the installed versions, if it is not."""
        try:
            versions = catalog.installed_versions(item.package.id)
        except CatalogError as err:
            logger.info("Cannot confirm the upgrade of %s: %s", item.package.id, err)
            return None
        if not versions:
            return NOT_INSTALLED.format(name=name)
        if cls._upgraded(item, versions):
            return None
        return OLD_VERSION.format(
            name=name, version=DisplayText.cell(item.package.installed_version, limit=40)
        )

    @staticmethod
    def _upgraded(item: PlanItem, versions: tuple[str, ...]) -> bool:
        """True unless the old version is still there and nothing reached the target.

        Many programs register a version that differs from the catalog's, so any
        change from the old version counts. Unknown versions cannot be compared.
        """
        old, target = item.package.installed_version, item.target_version
        if old is None or item.package.has_unknown_version:
            return True
        if target is not None and any(WinGetVersion.at_least(v, target) for v in versions):
            return True
        return WinGetVersion.key(old) not in {WinGetVersion.key(v) for v in versions}


@dataclass(frozen=True, slots=True)
class Confirmation:
    """Wait until WinGet lists what a step should have left before it counts as done.

    Many installers and uninstallers start another program and exit, so WinGet
    reports success while the change is still going on, or after it was cancelled.
    """

    # None checks nothing and takes WinGet's word.
    state: InstalledState | None = None
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    catalog: PackageCatalog | None = None

    def confirm(
        self, item: PlanItem, result: ItemResult, report: ProgressSink, cancel: CancelToken
    ) -> ItemResult:
        """``result``, or a failure when WinGet still does not show the change after the wait.

        A step that needs a restart is not checked: Windows finishes it later.
        When WinGet cannot say, its reported result stands.
        """
        if (
            self.state is None
            or result.status is not ItemStatus.SUCCEEDED
            or result.reboot_required
        ):
            return result
        check = InstalledCheck(self.state, self.catalog)
        started = self.clock()
        next_note = started
        while (problem := check.problem(item)) is not None:
            now = self.clock()
            if cancel.is_interrupted or now - started >= WAIT_SECONDS:
                program, why = PROGRAMS[item.action]
                message = UNCONFIRMED.format(problem=problem, program=program, why=why)
                return replace(result, status=ItemStatus.FAILED, message=message)
            if now >= next_note:
                note = CONFIRMING.format(action=item.action, problem=problem)
                report(Progress(item.seq, ItemStatus.RUNNING, note, output=note))
                next_note = now + NOTE_SECONDS
            self.sleep(POLL_SECONDS)
        return result

    def after_failure(self, item: PlanItem, result: ItemResult) -> ItemResult:
        """``result``, marked when a failed upgrade left the package uninstalled.

        Some upgrades uninstall the old version first. A result without an exit
        code is not checked: its installer may still be working.
        """
        if (
            self.state is None
            or item.action is not Action.UPGRADE
            or result.status is not ItemStatus.FAILED
            or result.exit_code is None
            or self.state.is_installed(item.package.id) is not False
        ):
            return result
        return replace(result, old_removed=True, message=f"{OLD_REMOVED}; {result.message}")
