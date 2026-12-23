"""The plain ``winget`` command a user can run for a package themselves."""

from __future__ import annotations

import re
from typing import Final

from wingbay.core.pins import PinKind, PinRules
from wingbay.models import Action, InstallerScope, Package, PlanItem

# Words PowerShell and cmd both take without quotes.
PLAIN_WORD: Final = re.compile(r"^[A-Za-z0-9._+\-]+$")


class WingetCommand:
    """Build the ``winget`` command equivalent to what WinGBay runs.

    The command does what WinGBay does for the item: the exact id, the source,
    the pinned version for an upgrade, and the scope for an install or an
    uninstall. It leaves out ``--silent`` so the installer can show its own
    progress and errors when the user runs it by hand.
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
        if action is Action.UPGRADE and version is not None:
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
        """The command WinGBay runs: the shown command plus silent, non-interactive flags."""
        args = [*cls.arguments(item), "--silent", "--disable-interactivity"]
        if item.action is not Action.UNINSTALL:
            args += ["--accept-source-agreements", "--accept-package-agreements"]
        if log is not None:
            args += ["--log", log]
        return args

    @staticmethod
    def pin_add(package: Package, kind: PinKind, version: str | None = None) -> list[str]:
        """Return ``winget pin add`` for ``package``; an existing pin is replaced.

        Raises:
            PinError: If the id, source, or range is unsafe or does not fit ``kind``.
        """
        gated = PinRules.check(package, kind, version)
        args = ["winget", "pin", "add", "--exact", "--id", package.id]
        # A package with no source can only be pinned as installed.
        args += ["--source", package.source] if package.source is not None else ["--installed"]
        if gated is not None:
            args += ["--version", gated]
        if kind is PinKind.BLOCKING:
            args.append("--blocking")
        return [*args, "--force"]

    @staticmethod
    def pin_remove(package_id: str, source: str | None) -> list[str]:
        """Return ``winget pin remove`` for one pin.

        Raises:
            PinError: If the id or source is unsafe.
        """
        PinRules.check_package(package_id, source)
        args = ["winget", "pin", "remove", "--exact", "--id", package_id]
        return args + (["--source", source] if source is not None else [])

    @classmethod
    def text(cls, item: PlanItem) -> str:
        """Return the command for a plan item as one line to paste into PowerShell."""
        return cls.join(cls.arguments(item))

    @classmethod
    def for_row(cls, action: Action, package: Package) -> str:
        """Return the command for a list row, before any plan exists."""
        version = package.available_version if action is Action.UPGRADE else None
        return cls.join(cls.build(action, package, version))

    @classmethod
    def join(cls, args: list[str]) -> str:
        """Join arguments into one PowerShell line."""
        return " ".join(cls.quote(arg) for arg in args)

    @staticmethod
    def quote(arg: str) -> str:
        """Quote ``arg`` for PowerShell when it is not a plain word."""
        if PLAIN_WORD.fullmatch(arg):
            return arg
        return "'" + arg.replace("'", "''") + "'"
