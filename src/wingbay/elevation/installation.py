"""Install, check, and remove the broker script under Program Files."""

from __future__ import annotations

import base64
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
INSTALL_TIMEOUT_MS: Final = 120_000
# Run elevated by `wingbay broker install`. {source}, {target}, and {sha} are
# filled in below; the hash is pinned so a swapped source file is refused.
INSTALL_SCRIPT: Final = r"""
$ErrorActionPreference = 'Stop'
$source = '{source}'
$root = '{home}'
$target = [System.IO.Path]::Combine($root, '{script}')
$staged = $target + '.new'
[void][System.IO.Directory]::CreateDirectory($root)
$acl = New-Object System.Security.AccessControl.DirectorySecurity
$acl.SetSecurityDescriptorSddlForm('D:PAI(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)(A;OICI;0x1200a9;;;BU)')
[System.IO.Directory]::SetAccessControl($root, $acl)
[System.IO.File]::Copy($source, $staged, $true)
$sha = [System.Security.Cryptography.SHA256]::Create()
$stream = [System.IO.File]::OpenRead($staged)
try {{ $bytes = $sha.ComputeHash($stream) }}
finally {{ $stream.Dispose() }}
$hash = [System.BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
if ($hash -ne '{sha}') {{ [System.IO.File]::Delete($staged); exit 2 }}
if ([System.IO.File]::Exists($target)) {{ [System.IO.File]::Delete($target) }}
[System.IO.File]::Move($staged, $target)
exit 0
"""
UNINSTALL_SCRIPT: Final = r"""
$ErrorActionPreference = 'Stop'
$root = '{home}'
if ([System.IO.Directory]::Exists($root)) {{
    [System.IO.Directory]::Delete($root, $true)
}}
exit 0
"""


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
        with resources.as_file(PackagedBroker.script()) as source:
            script = INSTALL_SCRIPT.format(
                source=self._quote(str(source)),
                home=self._quote(str(self.home)),
                script=SCRIPT_NAME,
                sha=self.expected_sha256,
            )
            self._run_elevated(script, "install")
        if self.state() is not BrokerState.READY:
            msg = "The broker was copied but its hash does not match"
            raise BrokerError(msg)

    def uninstall(self) -> None:
        """Remove the broker folder (one UAC prompt). The audit log is kept."""
        script = UNINSTALL_SCRIPT.format(home=self._quote(str(self.home)))
        self._run_elevated(script, "uninstall")

    # Internals

    def _run_elevated(self, script: str, action: str) -> None:
        """Run ``script`` in an elevated Windows PowerShell and check its exit code."""
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        parameters = f"-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {encoded}"
        process = self._win32.shell_execute_runas(str(self.powershell_path), parameters)
        try:
            code = self._win32.wait_process(process.handle, INSTALL_TIMEOUT_MS)
        finally:
            self._win32.close(process.handle)
        if code != 0:
            msg = f"Broker {action} failed (exit code {code})"
            raise BrokerError(msg)

    @staticmethod
    def _quote(value: str) -> str:
        """Escape ``value`` for a single-quoted PowerShell string."""
        return value.replace("'", "''")


class PackagedBroker:
    """The broker script and its hash as shipped in the wheel."""

    @staticmethod
    def script() -> resources.abc.Traversable:
        """The packaged broker script."""
        return resources.files("wingbay.resources") / SCRIPT_NAME

    @staticmethod
    def sha256() -> str:
        """The pinned hash from ``broker.sha256``."""
        text = (resources.files("wingbay.resources") / HASH_NAME).read_text(encoding="ascii")
        return text.split()[0].strip().lower()
