"""Confirm that an uninstall WinGet called successful really removed the package."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Final

from wingbay.packages import Action
from wingbay.planning import PlanItem
from wingbay.runs.core.models import CancelToken, ItemResult, ItemStatus, Progress, ProgressSink
from wingbay.runs.core.ports import InstalledState
from wingbay.shared import DisplayText

logger = logging.getLogger(__name__)

CONFIRMING: Final = "Waiting for the uninstaller to finish: {name} is still installed"
STILL_INSTALLED: Final = (
    "WinGet reported success, but {name} is still installed; "
    "its uninstaller may still be running or was cancelled"
)
POLL_SECONDS: Final = 2.0
# Long enough to click through an uninstaller's own window.
WAIT_SECONDS: Final = 120.0
# While waiting, say so again this often.
NOTE_SECONDS: Final = 30.0


@dataclass(frozen=True, slots=True)
class RemovalCheck:
    """Wait until an uninstalled package is gone before the step counts as done.

    Many uninstallers copy themselves elsewhere, start the copy, and exit, so
    WinGet reports success while the program is still installed.
    """

    # None checks nothing and takes WinGet's word.
    state: InstalledState | None = None
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic

    def confirm(
        self, item: PlanItem, result: ItemResult, report: ProgressSink, cancel: CancelToken
    ) -> ItemResult:
        """``result``, or a failure when the package is still installed after the wait.

        An uninstall that needs a restart is not checked: Windows finishes it
        later. When WinGet cannot say, its reported result stands.
        """
        if (
            self.state is None
            or item.action is not Action.UNINSTALL
            or result.status is not ItemStatus.SUCCEEDED
            or result.reboot_required
        ):
            return result
        name = DisplayText.cell(item.package.name, limit=60)
        started = self.clock()
        next_note = started
        while (installed := self.state.is_installed(item.package.id)) is True:
            now = self.clock()
            if cancel.is_interrupted or now - started >= WAIT_SECONDS:
                message = STILL_INSTALLED.format(name=name)
                return replace(result, status=ItemStatus.FAILED, message=message)
            if now >= next_note:
                note = CONFIRMING.format(name=name)
                report(Progress(item.seq, ItemStatus.RUNNING, note, output=note))
                next_note = now + NOTE_SECONDS
            self.sleep(POLL_SECONDS)
        if installed is None:
            logger.info("Cannot confirm that %s was removed", item.package.id)
        return result
