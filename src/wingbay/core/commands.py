"""The plain ``winget`` command a user can run for a plan item themselves."""

from __future__ import annotations

import re
from typing import Final

from wingbay.models import Action, PlanItem

# Words PowerShell and cmd both take without quotes.
PLAIN_WORD: Final = re.compile(r"^[A-Za-z0-9._+\-]+$")


class WingetCommand:
    """Build the ``winget`` command equivalent to a plan item.

    The command does what WinGBay does for the item: the exact id, the source,
    the pinned version for an upgrade, and the installed scope for an
    uninstall. It leaves out ``--silent`` so the installer can show its own
    progress and errors when the user runs it by hand.
    """

    @staticmethod
    def arguments(item: PlanItem) -> list[str]:
        """Return the command as a list of arguments, starting with ``winget``."""
        args = ["winget", str(item.action), "--exact", "--id", item.package.id]
        if item.action is Action.UPGRADE and item.target_version is not None:
            args += ["--version", item.target_version]
        if item.package.source is not None:
            args += ["--source", item.package.source]
        if item.action is Action.UNINSTALL and item.scope.cli_value is not None:
            args += ["--scope", item.scope.cli_value]
        return args

    @classmethod
    def text(cls, item: PlanItem) -> str:
        """Return the command as one line to paste into PowerShell."""
        return " ".join(cls.quote(arg) for arg in cls.arguments(item))

    @staticmethod
    def quote(arg: str) -> str:
        """Quote ``arg`` for PowerShell when it is not a plain word."""
        if PLAIN_WORD.fullmatch(arg):
            return arg
        return "'" + arg.replace("'", "''") + "'"
