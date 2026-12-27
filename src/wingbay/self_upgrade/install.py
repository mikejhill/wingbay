"""How Wingbay was installed, whether its commands are intact, and the newest version (ADR-0020).

A uv tool install keeps the real launchers (``wgb.exe``, ``wingbay.exe``) in
the tool's environment and copies them to uv's bin folder. When a launcher is
in use while uv upgrades, the copy fails and the command can go missing; uv
then reports nothing to upgrade. ``uv tool install wingbay --force`` repairs it
once Wingbay is closed.
"""

from __future__ import annotations

import gc
import hashlib
import importlib
import json
import logging
import os
import shutil
import sys
import tomllib
import urllib.request
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

logger = logging.getLogger(__name__)

RECEIPT: Final = "uv-receipt.toml"
# Verified to restore missing or stale launchers once Wingbay is closed.
REPAIR: Final = "uv tool install wingbay --force"
PYPI_URL: Final = "https://pypi.org/pypi/wingbay/json"
PYPI_TIMEOUT: Final = 10.0
# A launcher moved aside by an upgrade ends in this; the running one goes at the next start.
ASIDE: Final = ".old"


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

    def release_launchers(self) -> None:
        """Let uv replace the launchers, the running one included.

        Windows refuses to overwrite or delete a running program but allows a
        rename, so each launcher moves aside and a copy takes its place at once.

        Raises:
            OSError: If a launcher cannot be moved or copied; it is back in place.
        """
        # A launcher ends in a zip that Python runs, so it is on sys.path. Reading a version
        # with importlib.metadata leaves that zip open in a cache, and Windows then refuses
        # the rename.
        importlib.invalidate_caches()
        gc.collect()
        for launcher in self.launchers():
            for path in (launcher.installed, launcher.source):
                if not path.is_file():
                    continue
                aside = path.with_name(f"{path.name}.{os.getpid()}{ASIDE}")
                path.rename(aside)
                try:
                    shutil.copy2(aside, path)
                except OSError:
                    aside.replace(path)
                    raise

    def restore_launchers(self) -> None:
        """Copy the tool's own launcher over each one that is missing or out of date, as uv does."""
        for launcher in self.launchers():
            try:
                if launcher.problem() is not None and launcher.source.is_file():
                    shutil.copy2(launcher.source, launcher.installed)
            except OSError as err:
                logger.warning("Cannot restore %s: %s", launcher.installed, err)

    def sweep(self) -> None:
        """Delete launchers an upgrade moved aside; one that still runs stays for next time."""
        for launcher in self.launchers():
            for path in (launcher.installed, launcher.source):
                for aside in path.parent.glob(f"{path.name}.*{ASIDE}"):
                    try:
                        aside.unlink()
                    except OSError as err:
                        logger.debug("Cannot delete %s yet: %s", aside, err)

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
