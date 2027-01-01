"""What WinGet's and Windows Installer's exit codes mean."""

from __future__ import annotations

from typing import Final


class ExitCodes:
    """WinGet and installer exit codes the app treats specially."""

    # The change applied but takes effect after a restart.
    REBOOT_SUCCESS: Final = frozenset({0x8A150109, 0x8A15010B, 3010, 1641})
    REBOOT_FAILED: Final = 0x8A15010A
    # The manifest says WinGet may not upgrade the package.
    UPGRADE_DENIED: Final = 0x8A150114
    # Installer exit codes are small; larger values read better as HRESULTs.
    HEX_ABOVE: Final = 0xFFFF
    # Unsigned values from here up are small negative exit codes, not HRESULTs.
    SMALL_NEGATIVE: Final = 0xFFFF0000
    NAMES: Final = {
        0x8A150010: "no applicable installer",
        0x8A150011: "installer hash mismatch",
        0x8A150052: "portable package change failed",
        0x8A150114: "the manifest does not allow upgrades through WinGet",
        0x8A150014: "package not found",
        0x8A150016: "several versions installed",
        0x8A15002B: "no applicable upgrade",
        0x8A15003A: "blocked by policy",
        0x8A150061: "already installed",
        0x8A150101: "package in use",
        0x8A150109: "restart required to finish",
        0x8A15010A: "Windows must restart first",
        0x8A15010B: "restart required to finish",
        0x8A15010C: "cancelled by the user",
        0x8A15010F: "installer blocked by policy",
        0x8A150030: "uninstall failed",
        0x800704C7: "Windows did not start the installer",
        1602: "cancelled by the user",
        1618: "another installation is in progress",
        1730: "needs administrator rights",
        1641: "restart started",
        3010: "restart required to finish",
    }
    # Plain-English meaning and what to try, for the codes users meet most.
    EXPLANATIONS: Final = {
        0x8A150010: "WinGet found no installer in the manifest that fits this PC: the scope "
        "(user or machine), architecture, installer type, or locale does not match.",
        0x8A150011: "The download differs from what the WinGet manifest expects, so "
        "nothing was installed. Usually the publisher has replaced the file and the "
        "manifest has not caught up yet; try again in a few days.",
        0x8A150014: "No package with this id exists in the source.",
        0x8A150016: "Several versions of this package are installed, and WinGet was not told "
        "which one to use; nothing changed. Refresh the list, then uninstall it again and "
        "choose the versions.",
        0x8A150052: "WinGet could not replace the portable package's files, often because "
        "a program from its folder was running. The old version may be incomplete.",
        0x8A150114: "The publisher's manifest does not allow WinGet to upgrade this "
        "package; nothing changed. Upgrade it with the publisher's own updater, or pin "
        "it (p) so selecting all upgrades skips it.",
        0x8A15002B: "WinGet found no newer version that can upgrade the installed one.",
        0x8A15003A: "A group policy blocks this operation.",
        0x8A150061: "The package is already installed.",
        0x8A150101: "The application is running; close it and try again.",
        0x8A150109: "The change succeeded and finishes after a restart.",
        0x8A15010A: "Windows must restart before this can install. Restart, then run it again.",
        0x8A15010B: "The change succeeded and finishes after a restart.",
        0x8A15010C: "The installer was cancelled.",
        0x8A15010F: "A policy blocks this installer.",
        0x800704C7: "Windows did not start the installer. Its permission prompt may have been "
        "declined, or its file may have been missing: a cleanup or security tool can remove "
        "it from the temporary folder. Run it again.",
        1602: "The installer was cancelled.",
        1603: "The installer hit a fatal error; WinGet's log has the installer's own messages.",
        1618: "Another installation was running, so this one did not start; nothing changed.",
        1730: "Removing it needs administrator rights.",
        1641: "The installer started a restart.",
        3010: "The change succeeded and finishes after a restart.",
    }

    @staticmethod
    def unsigned(code: int) -> int:
        """Return ``code`` as an unsigned 32-bit value (HRESULTs arrive signed)."""
        return code & 0xFFFFFFFF

    @classmethod
    def needs_reboot(cls, code: int) -> bool:
        """True when ``code`` reports success pending a restart."""
        return cls.unsigned(code) in cls.REBOOT_SUCCESS

    @classmethod
    def is_denied(cls, code: int | None) -> bool:
        """True when the manifest does not let WinGet upgrade the package."""
        return code is not None and cls.unsigned(code) == cls.UPGRADE_DENIED

    @classmethod
    def is_success(cls, code: int) -> bool:
        """True for zero and the success-with-restart codes."""
        return code == 0 or cls.needs_reboot(code)

    @classmethod
    def explain(cls, code: int) -> str | None:
        """Return what ``code`` means in plain English, when known."""
        return cls.EXPLANATIONS.get(cls.unsigned(code))

    @classmethod
    def describe(cls, code: int) -> str:
        """Return a short description such as ``0x8A15002B (no applicable upgrade)``."""
        value = cls.unsigned(code)
        text = f"0x{value:08X}" if value > cls.HEX_ABOVE else str(value)
        if value >= cls.SMALL_NEGATIVE:
            # A small negative exit code, such as -5, read as unsigned (0xFFFFFFFB).
            text = f"{value - 2**32} (0x{value:08X})"
        name = cls.NAMES.get(value)
        return text if name is None else f"{text} ({name})"
