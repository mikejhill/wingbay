"""How Wingbay itself was installed, whether its commands are intact, and its upgrade (ADR-0020).

A uv tool install keeps the real launchers (``wgb.exe``, ``wingbay.exe``) in
the tool's environment and copies them to uv's bin folder. When a launcher is
in use while uv upgrades, the copy fails and the command can go missing; uv
then reports nothing to upgrade. ``uv tool install wingbay --force`` repairs it
once Wingbay is closed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
from dataclasses import dataclass
from enum import StrEnum
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Final

from wingbay.backend.bridge import BridgeCommand

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

logger = logging.getLogger(__name__)

RECEIPT: Final = "uv-receipt.toml"
# Verified to restore missing or stale launchers once Wingbay is closed.
REPAIR: Final = "uv tool install wingbay --force"
PYPI_URL: Final = "https://pypi.org/pypi/wingbay/json"
PYPI_TIMEOUT: Final = 10.0
HELPER: Final = "self-upgrade.ps1"
CREATE_NEW_CONSOLE: Final = 0x00000010


class InstallKind(StrEnum):
    """How this copy of Wingbay was installed."""

    UV = "uv tool"
    PIPX = "pipx"
    PIP = "pip"
    SOURCE = "source checkout"


@dataclass(frozen=True, slots=True)
class Launcher:
    """One command uv put in its bin folder, and the tool's own copy of it."""

    name: str
    installed: Path
    source: Path

    def problem(self) -> str | None:
        """Why the command is not the tool's launcher, or None when it is."""
        if not self.installed.is_file():
            return f"The {self.name} command is missing from {self.installed.parent}."
        if not self.source.is_file():
            return None
        if Install.digest(self.installed) != Install.digest(self.source):
            return f"The {self.name} command in {self.installed.parent} is out of date."
        return None


class Install:
    """This copy of Wingbay: its kind, its launchers, and the commands to upgrade or repair it."""

    def __init__(self, prefix: Path | None = None, package: Path | None = None) -> None:
        self.prefix = prefix if prefix is not None else Path(sys.prefix)
        self.package = package if package is not None else Path(__file__).resolve().parent.parent

    @property
    def kind(self) -> InstallKind:
        """How this copy was installed: uv tool, pipx, a source checkout, or pip."""
        if (self.prefix / RECEIPT).is_file():
            return InstallKind.UV
        parts = [part.casefold() for part in self.prefix.parts]
        if "pipx" in parts and "venvs" in parts:
            return InstallKind.PIPX
        if not self.package.is_relative_to(self.prefix):
            return InstallKind.SOURCE
        return InstallKind.PIP

    def launchers(self) -> list[Launcher]:
        """The commands uv's receipt says it installed; empty for other installs."""
        try:
            receipt = tomllib.loads((self.prefix / RECEIPT).read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            return []
        found: list[Launcher] = []
        for entry in receipt.get("tool", {}).get("entrypoints", []):
            name, path = entry.get("name"), entry.get("install-path")
            if isinstance(name, str) and isinstance(path, str):
                installed = Path(path)
                found.append(Launcher(name, installed, self.prefix / "Scripts" / installed.name))
        return found

    def problems(self) -> list[str]:
        """What is wrong with the commands, each with the repair; empty when all is well."""
        try:
            found = [p for launcher in self.launchers() if (p := launcher.problem()) is not None]
        except OSError as err:
            logger.warning("Cannot check the Wingbay commands: %s", err)
            return []
        if not found:
            return []
        return [*found, f"To repair it, close Wingbay, then run: {REPAIR}"]

    def upgrade_hint(self) -> str:
        """How to upgrade this kind of install by hand."""
        commands = {
            InstallKind.UV: "uv tool upgrade wingbay",
            InstallKind.PIPX: "pipx upgrade wingbay",
            InstallKind.PIP: f'"{sys.executable}" -m pip install --upgrade wingbay',
        }
        if self.kind is InstallKind.SOURCE:
            return "Close Wingbay, then run git pull and uv sync in the checkout."
        return f"Close Wingbay, then run: {commands[self.kind]}"

    @staticmethod
    def digest(path: Path) -> str:
        """The SHA-256 of a file."""
        return hashlib.sha256(path.read_bytes()).hexdigest()


class PyPI:
    """The newest released version, from PyPI."""

    @staticmethod
    def latest() -> str:
        """The newest release's version; raises OSError, ValueError, or TypeError if unknown."""
        with urllib.request.urlopen(PYPI_URL, timeout=PYPI_TIMEOUT) as response:
            data = json.load(response)
        version = data.get("info", {}).get("version")
        if not isinstance(version, str):
            msg = "PyPI gave no version"
            raise TypeError(msg)
        return version

    @staticmethod
    def newer(latest: str, current: str) -> bool:
        """True when ``latest`` is a later release than ``current``."""

        def parts(version: str) -> tuple[int, ...]:
            numbers: list[int] = []
            for part in version.split("."):
                digits = "".join(ch for ch in part if ch.isdigit()) if part[:1].isdigit() else ""
                if not digits:
                    break
                numbers.append(int(digits))
            return tuple(numbers)

        return parts(latest) > parts(current)


@dataclass(frozen=True, slots=True)
class SelfUpgradeResult:
    """What ``wgb self-upgrade`` did: lines to print and the exit code."""

    lines: list[str]
    ok: bool = True


class SelfUpgrade:
    """Upgrade Wingbay from a helper window that waits for every Wingbay window to close."""

    def __init__(
        self,
        install: Install,
        current: str,
        *,
        latest: Callable[[], str] = PyPI.latest,
        uv: Callable[[], str | None] = lambda: shutil.which("uv"),
        launch: Callable[[Sequence[str]], None] | None = None,
    ) -> None:
        self.install = install
        self.current = current
        self._latest = latest
        self._uv = uv
        self._launch = launch or self._start

    def run(self) -> SelfUpgradeResult:
        """Start the upgrade, or say why not and what to run instead."""
        install = self.install
        if install.kind is not InstallKind.UV:
            return SelfUpgradeResult(
                [
                    f"Wingbay is installed as a {install.kind.value}; it cannot upgrade itself.",
                    install.upgrade_hint(),
                ],
                ok=False,
            )
        try:
            latest = self._latest()
        except (OSError, ValueError, TypeError) as err:
            return SelfUpgradeResult([f"Cannot check PyPI for a newer version: {err}"], ok=False)
        problems = install.problems()
        if not PyPI.newer(latest, self.current):
            return SelfUpgradeResult(
                [f"Wingbay {self.current} is the newest version.", *problems], ok=not problems
            )
        uv = self._uv()
        if uv is None:
            return SelfUpgradeResult(
                ["uv is not on PATH.", install.upgrade_hint()],
                ok=False,
            )
        launchers = install.launchers()
        self._launch(self.command(uv, latest, [str(launcher.installed) for launcher in launchers]))
        return SelfUpgradeResult(
            [
                f"Upgrading Wingbay {self.current} to {latest} in a new window.",
                "It waits for every Wingbay window to close, then upgrades and reopens Wingbay.",
            ]
        )

    def command(self, uv: str, latest: str, launchers: list[str]) -> list[str]:
        """The helper window's command line: a readable script with plain arguments."""
        script = self.copy_helper()
        return [
            str(BridgeCommand.powershell()),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-ToolDir",
            str(self.install.prefix),
            "-Uv",
            uv,
            "-From",
            self.current,
            "-To",
            latest,
            "-Launchers",
            "|".join(launchers),
        ]

    @staticmethod
    def copy_helper() -> Path:
        """Copy the helper script out of the tool's folder, which the upgrade replaces."""
        folder = Path(tempfile.mkdtemp(prefix="wingbay-upgrade-"))
        target = folder / HELPER
        target.write_bytes(resources.files("wingbay.resources").joinpath(HELPER).read_bytes())
        return target

    @staticmethod
    def _start(command: Sequence[str]) -> None:
        """Open the helper in its own console window, detached from this process."""
        flags = CREATE_NEW_CONSOLE if sys.platform == "win32" else 0
        subprocess.Popen(  # noqa: S603 - fixed program, arguments from this install
            list(command), creationflags=flags, close_fds=True
        )
