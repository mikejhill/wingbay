"""Install, check, and remove the broker script under Program Files."""

from __future__ import annotations

import hashlib
import logging
import sys
from importlib import resources
from pathlib import Path
from typing import Final

from wingbay.core.ports import BrokerState
from wingbay.elevation.win32 import (
    FOLDERID_PROGRAM_DATA,
    FOLDERID_PROGRAM_FILES,
    FOLDERID_SYSTEM,
    Win32,
)
from wingbay.exceptions import BrokerError

logger = logging.getLogger(__name__)

HOME_NAME: Final = "WinGBay"
SCRIPT_NAME: Final = "broker.ps1"
HASH_NAME: Final = "broker.sha256"
SETUP_NAME: Final = "install-broker.ps1"
INSTALL_TIMEOUT_MS: Final = 120_000
# install-broker.ps1 exit codes.
SETUP_HASH_MISMATCH: Final = 2
SETUP_INVALID: Final = 3


class BrokerInstallation:
    """Where the broker lives and whether the installed copy is trusted."""

    def __init__(self, win32: Win32) -> None:
        self._win32 = win32

    @property
    def home(self) -> Path:
        r"""``%ProgramFiles%\WinGBay`` from the known-folder API, not env vars."""
        return Path(self._win32.known_folder(FOLDERID_PROGRAM_FILES)) / HOME_NAME

    @property
    def script_path(self) -> Path:
        """The installed broker script."""
        return self.home / SCRIPT_NAME

    @property
    def audit_log(self) -> Path:
        """The broker's append-only audit log."""
        return Path(self._win32.known_folder(FOLDERID_PROGRAM_DATA)) / HOME_NAME / "audit.log"

    @property
    def powershell_path(self) -> Path:
        """The in-box Windows PowerShell 5.1 executable."""
        system = Path(self._win32.known_folder(FOLDERID_SYSTEM))
        return system / "WindowsPowerShell" / "v1.0" / "powershell.exe"

    @property
    def expected_sha256(self) -> str:
        """The hash of the broker script shipped with this version."""
        return PackagedBroker.sha256()

    def state(self) -> BrokerState:
        """Report whether the installed broker matches this version."""
        if sys.platform != "win32":
            return BrokerState.UNSUPPORTED
        try:
            data = self.script_path.read_bytes()
        except FileNotFoundError:
            return BrokerState.NOT_INSTALLED
        except OSError as err:
            logger.warning("Cannot read the installed broker: %s", err)
            return BrokerState.NOT_INSTALLED
        if hashlib.sha256(data).hexdigest() != self.expected_sha256:
            return BrokerState.HASH_MISMATCH
        return BrokerState.READY

    def install(self) -> None:
        """Copy the packaged broker into Program Files (one UAC prompt).

        Raises:
            BrokerError: If the prompt is declined or the copy fails.
        """
        with (
            resources.as_file(PackagedBroker.setup()) as setup,
            resources.as_file(PackagedBroker.script()) as source,
        ):
            self._run_elevated(
                setup,
                ["-Action", "Install", "-Source", source, "-Sha256", self.expected_sha256],
                "install",
            )
        if self.state() is not BrokerState.READY:
            msg = "The broker was copied but its hash does not match"
            raise BrokerError(msg)

    def uninstall(self) -> None:
        """Remove the broker folder (one UAC prompt). The audit log is kept."""
        with resources.as_file(PackagedBroker.setup()) as setup:
            self._run_elevated(setup, ["-Action", "Uninstall"], "uninstall")

    # Internals

    def _run_elevated(self, setup: Path, arguments: list[str | Path], action: str) -> None:
        """Run ``install-broker.ps1`` in an elevated Windows PowerShell and check its exit code.

        The command line is plain words and quoted paths, so the UAC prompt's
        details show exactly what runs.
        """
        parameters = " ".join(
            [
                "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File",
                self.quote(setup),
                *(self.quote(a) if isinstance(a, Path) else a for a in arguments),
            ]
        )
        process = self._win32.shell_execute_runas(str(self.powershell_path), parameters)
        try:
            code = self._win32.wait_process(process.handle, INSTALL_TIMEOUT_MS)
        finally:
            self._win32.close(process.handle)
        if code == SETUP_HASH_MISMATCH:
            msg = f"Broker {action} failed: the copied broker's hash does not match"
            raise BrokerError(msg)
        if code == SETUP_INVALID:
            msg = f"Broker {action} failed: the packaged broker is missing or its hash is malformed"
            raise BrokerError(msg)
        if code != 0:
            msg = f"Broker {action} failed (exit code {code})"
            raise BrokerError(msg)

    @staticmethod
    def quote(path: Path) -> str:
        """Double-quote a path for a command line; Windows paths cannot contain quotes.

        Raises:
            BrokerError: If the path contains a double quote.
        """
        text = str(path)
        if '"' in text:
            msg = f"Unexpected quote in path: {text}"
            raise BrokerError(msg)
        return f'"{text}"'


class PackagedBroker:
    """The broker script and its hash as shipped in the wheel."""

    @staticmethod
    def script() -> resources.abc.Traversable:
        """The packaged broker script."""
        return resources.files("wingbay.resources") / SCRIPT_NAME

    @staticmethod
    def setup() -> resources.abc.Traversable:
        """The packaged script that installs and removes the broker, run elevated."""
        return resources.files("wingbay.resources") / SETUP_NAME

    @staticmethod
    def sha256() -> str:
        """The pinned hash from ``broker.sha256``."""
        text = (resources.files("wingbay.resources") / HASH_NAME).read_text(encoding="ascii")
        return text.split()[0].strip().lower()
