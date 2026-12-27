"""The plain ``winget pin`` commands a user can run themselves."""

from __future__ import annotations

from wingbay.packages import Package
from wingbay.pins.models import PinKind, PinRules


class PinCommand:
    """Build the ``winget pin`` commands Wingbay runs and shows."""

    @staticmethod
    def add(package: Package, kind: PinKind, version: str | None = None) -> list[str]:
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
    def remove(package_id: str, source: str | None) -> list[str]:
        """Return ``winget pin remove`` for one pin.

        Raises:
            PinError: If the id or source is unsafe.
        """
        PinRules.check_package(package_id, source)
        args = ["winget", "pin", "remove", "--exact", "--id", package_id]
        return args + (["--source", source] if source is not None else [])
