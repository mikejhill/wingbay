"""Find out, before a run, whether the installed broker would refuse it.

The broker itself refuses to run while WinGet settings or policies weaken what
it runs (``EnvironmentGuard`` in ``broker.ps1``), but it only says so after its
UAC prompt. These are the same checks, made unelevated, so Review can warn
first. They are advice: the broker checks again and has the final word.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
from collections.abc import Callable
from typing import Final

from wingbay.core.ports import BrokerProblem

logger = logging.getLogger(__name__)

# The lists in broker.ps1; a contract test keeps them equal.
UNSAFE_SETTINGS: Final = (
    "LocalManifestFiles",
    "InstallerHashOverride",
    "LocalArchiveMalwareScanOverride",
)
UNSAFE_POLICIES: Final = (
    "EnableLocalManifestFiles",
    "EnableHashOverride",
    "EnableLocalArchiveMalwareScanOverride",
)
POLICY_KEY: Final = r"SOFTWARE\Policies\Microsoft\Windows\AppInstaller"
EXPORT_TIMEOUT: Final = 15.0


class BrokerPreflight:
    """Read the WinGet settings and policies the broker refuses to run with."""

    def __init__(
        self,
        export: Callable[[], str | None] | None = None,
        policy: Callable[[str], bool] | None = None,
    ) -> None:
        self._export = export or self.exported_settings
        self._policy = policy or self.policy_enabled

    def problem(self) -> BrokerProblem | None:
        """Why the broker would refuse, or None when nothing is known to stop it."""
        for name in UNSAFE_POLICIES:
            if self._policy(name):
                return BrokerProblem(
                    f"the App Installer policy {name} is on",
                    "Turn the policy off in Group Policy, or ask whoever manages this PC.",
                )
        enabled = self.enabled(self._export() or "")
        for name in UNSAFE_SETTINGS:
            if name in enabled:
                return BrokerProblem(
                    f"the WinGet admin setting {name} is on",
                    "To fix it, run this in a terminal opened as administrator:\n"
                    f"  winget settings --disable {name}",
                )
        return None

    @staticmethod
    def enabled(exported: str) -> frozenset[str]:
        """Names of the admin settings that are on in ``winget settings export`` output."""
        try:
            data = json.loads(exported)
        except json.JSONDecodeError:
            return frozenset()
        admin = data.get("adminSettings") if isinstance(data, dict) else None
        if not isinstance(admin, dict):
            return frozenset()
        return frozenset(str(name) for name, value in admin.items() if value is True)

    @staticmethod
    def exported_settings() -> str | None:
        """The output of ``winget settings export``, or None when it cannot be read."""
        winget = shutil.which("winget")
        if winget is None:
            return None
        try:
            done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
                [winget, "settings", "export"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=EXPORT_TIMEOUT,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired) as err:
            logger.info("Cannot read the WinGet settings: %s", err)
            return None
        return done.stdout.decode("utf-8", errors="replace").strip()

    @staticmethod
    def policy_enabled(name: str) -> bool:
        """True when the App Installer group policy ``name`` is on."""
        if sys.platform != "win32":
            return False
        import winreg  # noqa: PLC0415 - Windows only

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, POLICY_KEY) as key:
                value, _kind = winreg.QueryValueEx(key, name)
        except OSError:
            return False
        return bool(value == 1)
