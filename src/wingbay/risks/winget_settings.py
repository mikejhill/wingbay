"""Read the WinGet settings and policies that let a WinGet flag skip a safety check.

Each one only allows a flag (``--manifest``, ``--ignore-security-hash``, or
``--ignore-local-archive-malware-scan``) that Wingbay never passes and the broker
refuses, so Wingbay runs the same either way. The user still hears about each
one once, before a run (ADR-0018).
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
from collections.abc import Callable
from typing import Final

from wingbay.packages import WingetRead
from wingbay.risks.errors import SettingsUnreadableError
from wingbay.risks.models import RiskySetting
from wingbay.shared import ExitCodes

logger = logging.getLogger(__name__)

POLICY_KEY: Final = r"SOFTWARE\Policies\Microsoft\Windows\AppInstaller"
EXPORT_TIMEOUT: Final = 15.0
ADMIN_FIX: Final = "To turn it off (admin terminal):\n  winget settings --disable {name}"
POLICY_FIX: Final = "Group Policy turns it on; change the policy to turn it off."
# Admin setting, the group policy that forces it, the flag it allows, and what the flag does.
RISKS: Final = (
    (
        "LocalManifestFiles",
        "EnableLocalManifestFiles",
        "--manifest",
        "install from unreviewed manifest files on this PC",
    ),
    (
        "InstallerHashOverride",
        "EnableHashOverride",
        "--ignore-security-hash",
        "run installers whose hash does not match their manifest",
    ),
    (
        "LocalArchiveMalwareScanOverride",
        "EnableLocalArchiveMalwareScanOverride",
        "--ignore-local-archive-malware-scan",
        "skip the malware scan of archive installers",
    ),
)


class WingetSettingsProbe:
    """SettingsProbe adapter: ``winget settings export`` and the App Installer policies."""

    def __init__(
        self,
        export: Callable[[], str | None] | None = None,
        policy: Callable[[str], bool] | None = None,
    ) -> None:
        self._export = export or self.exported_settings
        self._policy = policy or self.policy_enabled

    def risky(self) -> tuple[RiskySetting, ...]:
        """The risky settings and policies that are on, in a fixed order.

        Raises:
            SettingsUnreadableError: If WinGet's settings cannot be read; it has the policies.
        """
        exported = self._export()
        enabled = self.enabled(exported or "")
        found: list[RiskySetting] = []
        for setting, policy, flag, allows in RISKS:
            if self._policy(policy):
                found.append(RiskySetting(policy, flag, allows, POLICY_FIX))
            if setting in enabled:
                found.append(RiskySetting(setting, flag, allows, ADMIN_FIX.format(name=setting)))
        if exported is None:
            raise SettingsUnreadableError(tuple(found))
        return tuple(found)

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
            done = WingetRead.run([winget, "settings", "export"], EXPORT_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as err:
            logger.info("Cannot read the WinGet settings: %s", err)
            return None
        if done.returncode != 0:
            code = ExitCodes.describe(done.returncode)
            logger.warning("winget settings export: exit %s", code)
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
