"""The plain ``winget`` command a user can run for a package themselves."""

from __future__ import annotations

from wingbay.packages import Action, InstallerScope, Package
from wingbay.planning.models import PlanItem
from wingbay.shared import CommandLine


class WingetCommand:
    """Build the ``winget`` command equivalent to what Wingbay runs.

    The command does what Wingbay does for the item: the exact id, the source,
    the pinned version for an upgrade, the chosen version when an uninstall has
    one, and the scope for an install or an uninstall. It leaves out ``--silent``
    so the installer can show its own progress and errors when the user runs it
    by hand.
    """

    @staticmethod
    def build(
        action: Action,
        package: Package,
        version: str | None = None,
        scope: InstallerScope = InstallerScope.UNKNOWN,
    ) -> list[str]:
        """Return the command as a list of arguments, starting with ``winget``."""
        args = ["winget", str(action), "--exact", "--id", package.id]
        if action is not Action.INSTALL and version is not None:
            args += ["--version", version]
        if package.source is not None:
            args += ["--source", package.source]
        # Upgrades keep the installed scope, as winget does without --scope.
        if action is not Action.UPGRADE and scope.cli_value is not None:
            args += ["--scope", scope.cli_value]
        return args

    @classmethod
    def arguments(cls, item: PlanItem) -> list[str]:
        """Return the command for a plan item as a list of arguments.

        An item whose dependencies earlier steps install skips them, so WinGet
        does not install them again as the user (ADR-0022).
        """
        args = cls.build(item.action, item.package, item.target_version, item.scope)
        return [*args, "--skip-dependencies"] if item.skip_dependencies else args

    @classmethod
    def run_arguments(cls, item: PlanItem, log: str | None = None) -> list[str]:
        """The command Wingbay runs: the shown command plus silent, non-interactive flags."""
        args = [*cls.arguments(item), "--silent", "--disable-interactivity"]
        if item.action is not Action.UNINSTALL:
            args += ["--accept-source-agreements", "--accept-package-agreements"]
        if log is not None:
            args += ["--log", log]
        return args

    @classmethod
    def text(cls, item: PlanItem) -> str:
        """Return the command for a plan item as one line to paste into PowerShell."""
        return CommandLine.join(cls.arguments(item))

    @classmethod
    def for_row(cls, action: Action, package: Package) -> str:
        """Return the command for a list row, before any plan exists."""
        version = package.available_version if action is Action.UPGRADE else None
        return CommandLine.join(cls.build(action, package, version))
