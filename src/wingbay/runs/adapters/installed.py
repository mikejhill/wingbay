"""Ask WinGet whether one package is installed (read-only)."""

from __future__ import annotations

import logging
import shutil
import subprocess
from collections.abc import Sequence
from typing import Final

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
        found = shutil.which("winget")
        prefix = self._executable or ([found] if found is not None else [])
        if not prefix:
            return None
        command = [*prefix, "list", "--exact", "--id", package_id]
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
        if done.returncode == 0:
            return True
        if ExitCodes.unsigned(done.returncode) == NOT_FOUND:
            return False
        logger.warning("winget list %s: exit %s", package_id, ExitCodes.describe(done.returncode))
        return None
