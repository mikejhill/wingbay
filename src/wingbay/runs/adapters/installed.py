"""Ask WinGet whether one package is installed (read-only)."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from collections.abc import Sequence
from typing import Final

from wingbay.packages import InstallerScope
from wingbay.shared import ExitCodes

logger = logging.getLogger(__name__)

# APPINSTALLER_CLI_ERROR_NO_APPLICATIONS_FOUND: no installed package has the id.
NOT_FOUND: Final = 0x8A150014
LIST_TIMEOUT: Final = 60.0


class WingetInstalled:
    """InstalledState adapter over ``winget list``, run hidden.

    A new ``winget.exe`` reads the installed programs afresh each time.
    ``executable`` is the argv prefix that stands for ``winget``; tests pass a fake.
    """

    def __init__(self, executable: Sequence[str] | None = None) -> None:
        self._executable = list(executable) if executable is not None else None

    def is_installed(self, package_id: str) -> bool | None:
        """Whether ``package_id`` is installed, or None when WinGet cannot say."""
        done = self._list(package_id)
        if done is None:
            return None
        if done.returncode == 0:
            return True
        return False if ExitCodes.unsigned(done.returncode) == NOT_FOUND else None

    def versions(self, package_id: str, scope: InstallerScope) -> tuple[str, ...] | None:
        """Every installed version of ``package_id`` in ``scope``, or None when unreadable."""
        done = self._list(package_id, scope)
        if done is None:
            return None
        if done.returncode == 0:
            return ListedVersions.read(done.stdout.decode("utf-8", "replace"), package_id)
        return () if ExitCodes.unsigned(done.returncode) == NOT_FOUND else None

    def _list(
        self, package_id: str, scope: InstallerScope = InstallerScope.UNKNOWN
    ) -> subprocess.CompletedProcess[bytes] | None:
        """Run ``winget list`` for one package; None when it cannot run."""
        found = shutil.which("winget")
        prefix = self._executable or ([found] if found is not None else [])
        if not prefix:
            return None
        command = [*prefix, "list", "--exact", "--id", package_id]
        if scope.cli_value is not None:
            command += ["--scope", scope.cli_value]
        command += ["--disable-interactivity", "--accept-source-agreements"]
        try:
            done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
                command,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=LIST_TIMEOUT,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired) as err:
            logger.warning("winget list %s failed: %s", package_id, err)
            return None
        if done.returncode != 0 and ExitCodes.unsigned(done.returncode) != NOT_FOUND:
            code = ExitCodes.describe(done.returncode)
            logger.warning("winget list %s: exit %s", package_id, code)
        return done


class ListedVersions:
    """Read the Version column of ``winget list`` for one package.

    The column follows the id in every display language, so nothing reads the headers.
    """

    # A version, which WinGet prefixes when it knows only a bound, such as "> 1.2".
    VERSION: Final = re.compile(r"\s+((?:[<>] )?[^\s-]\S*)")
    CUT: Final = "\u2026"

    @classmethod
    def read(cls, table: str, package_id: str) -> tuple[str, ...] | None:
        """The versions, newest first as WinGet lists them; None when a row is not clear."""
        found: list[str] = []
        key = package_id.lower()
        for line in table.splitlines():
            # The name comes first and may hold the id too.
            at = line.lower().rfind(key)
            if at < 0:
                continue
            match = cls.VERSION.match(line, at + len(key))
            if match is None or cls.CUT in match[1]:
                logger.warning("winget list %s: a row has no clear version", package_id)
                return None
            found.append(match[1])
        return tuple(dict.fromkeys(found)) or None
