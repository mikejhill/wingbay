"""Run one read-only ``winget`` command, hidden, again when WinGet trips over itself."""

from __future__ import annotations

import logging
import subprocess
import time
from collections.abc import Sequence
from typing import Final

from wingbay.shared import ExitCodes

logger = logging.getLogger(__name__)

# WinGet's "internal error". A read now and then ends with it while another winget.exe
# runs; the same read then works (ADR-0044).
INTERNAL_ERROR: Final = 0x8A150001
ATTEMPTS: Final = 4
RETRY_SECONDS: Final = 0.1


class WingetRead:
    """Read with ``winget.exe``; for commands that change nothing, so they are safe to repeat."""

    @staticmethod
    def run(command: Sequence[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
        """The finished command, tried again after an internal error.

        Raises:
            OSError: If WinGet cannot start.
            subprocess.TimeoutExpired: If one attempt takes longer than ``timeout`` seconds.
        """
        attempt = 1
        while True:
            done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
                list(command),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if ExitCodes.unsigned(done.returncode) != INTERNAL_ERROR or attempt == ATTEMPTS:
                return done
            logger.info("winget %s: internal error on attempt %d", command[1], attempt)
            time.sleep(RETRY_SECONDS * attempt)
            attempt += 1
