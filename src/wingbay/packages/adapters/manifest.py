"""Dependencies and installer addresses, read with ``winget show`` (ADR-0022, ADR-0042).

The WinGet COM API does not expose either, so they come from ``winget show``.
Its labels are English; output in another language reads as unknown. Review then
says the package may prompt, and Details that the download site could not be read.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import threading
from typing import Final

from wingbay.packages.adapters.download_site import DownloadSite
from wingbay.packages.core.models import CatalogEntry, Dependency
from wingbay.shared import DisplayText, OutputDecoder

logger = logging.getLogger(__name__)

SHOW_TIMEOUT: Final = 60.0
FOUND: Final = re.compile(r"^Found (?P<name>.+) \[(?P<id>[^\]\s]+)\]\s*$")
VERSION: Final = re.compile(r"^Version:\s*(?P<version>\S+)\s*$")
INSTALLER: Final = "Installer:"
INSTALLER_URL: Final = re.compile(r"^\s+Installer Url:\s*(?P<url>\S+)\s*$")
SECTION: Final = re.compile(r"^(?P<indent>\s*)Dependencies:\s*$")
KIND: Final = re.compile(r"^\s*-\s*(?P<kind>[^:]+):\s*$")
REQUIRED: Final = re.compile(r"^(?P<id>[^\s\[]+)(?:\s*\[>=\s*(?P<min>[^\]\s]+)\])?$")
PACKAGES: Final = "Package Dependencies"


class ShowParser:
    """Parse ``winget show`` text into a :class:`CatalogEntry`."""

    @classmethod
    def parse(cls, text: str, source: str | None = None) -> CatalogEntry | None:
        """The entry, or None when the text is not an English ``winget show`` result."""
        lines = [DisplayText.clean(line).rstrip() for line in text.splitlines()]
        found = next((m for line in lines if (m := FOUND.match(line.strip()))), None)
        if found is None:
            return None
        version = next((m["version"] for line in lines if (m := VERSION.match(line))), None)
        packages, others = cls._dependencies(lines)
        return CatalogEntry(
            found["id"],
            found["name"],
            version,
            source,
            tuple(packages),
            tuple(others),
            cls._download_site(lines),
        )

    @staticmethod
    def _download_site(lines: list[str]) -> str | None:
        """The site of the address in the Installer block.

        That block comes last, after the free text the manifest's author wrote,
        so only what follows the last heading counts.
        """
        start = max((i for i, line in enumerate(lines) if line == INSTALLER), default=len(lines))
        url = next((m["url"] for line in lines[start:] if (m := INSTALLER_URL.match(line))), None)
        return DownloadSite.of(url) if url is not None else None

    @staticmethod
    def _dependencies(lines: list[str]) -> tuple[list[Dependency], list[str]]:
        """The package dependencies and the other kinds the Dependencies block lists."""
        packages: list[Dependency] = []
        others: list[str] = []
        start = next((i for i, line in enumerate(lines) if SECTION.match(line)), None)
        if start is None:
            return packages, others
        base = len(lines[start]) - len(lines[start].lstrip())
        kind: str | None = None
        for line in lines[start + 1 :]:
            if not line.strip():
                continue
            if len(line) - len(line.lstrip()) <= base:
                break
            if match := KIND.match(line):
                kind = str(match["kind"]).strip()
                if kind != PACKAGES:
                    others.append(kind)
            elif kind == PACKAGES and (match := REQUIRED.match(line.strip())):
                packages.append(Dependency(match["id"], match["min"]))
        return packages, others


class WingetShow:
    """DependencyReader over ``winget show``, run hidden; results are kept per version."""

    def __init__(self, executable: str | None = None) -> None:
        self._executable = executable
        self._known: dict[tuple[str, str | None, str | None], CatalogEntry | None] = {}
        self._lock = threading.Lock()

    def read(
        self, package_id: str, version: str | None = None, source: str | None = None
    ) -> CatalogEntry | None:
        """What ``winget show`` says about one version, or None when it cannot be read."""
        key = (package_id.casefold(), version, source)
        with self._lock:
            if key in self._known:
                return self._known[key]
        entry = self._show(package_id, version, source)
        if entry is not None:
            with self._lock:
                self._known[key] = entry
        return entry

    def _show(
        self, package_id: str, version: str | None, source: str | None
    ) -> CatalogEntry | None:
        winget = self._executable or shutil.which("winget")
        if winget is None:
            return None
        command = [winget, "show", "--exact", "--id", package_id]
        if version is not None:
            command += ["--version", version]
        if source is not None:
            command += ["--source", source]
        command += ["--disable-interactivity", "--accept-source-agreements"]
        try:
            done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
                command,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=SHOW_TIMEOUT,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired) as err:
            logger.warning("winget show %s failed: %s", package_id, err)
            return None
        text = OutputDecoder.decode(done.stdout)
        entry = ShowParser.parse(text, source) if done.returncode == 0 else None
        if entry is None:
            logger.info("No readable manifest for %s (exit %s)", package_id, done.returncode)
        elif entry.id.casefold() != package_id.casefold():
            logger.warning("winget show %s answered for %s", package_id, entry.id)
            return None
        return entry
