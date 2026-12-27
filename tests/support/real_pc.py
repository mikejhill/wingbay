"""Real, harmless test packages and what WinGet itself says about them (ADR-0028).

Checks go through ``winget.exe`` and the file system, never through Wingbay, so
Wingbay's own reading of the PC is not what proves its work.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from wingbay.backend.pins import WingetPins
from wingbay.core.pins import Pin

TIMEOUT: Final = 300


@dataclass(frozen=True, slots=True)
class RealPackage:
    """A package the tests may install, with an older version to upgrade from."""

    id: str
    old: str
    # Where its program lands, as a pattern below %LOCALAPPDATA% or %ProgramFiles%.
    program: str
    root: str = "LOCALAPPDATA"

    def programs(self) -> list[Path]:
        """The installed program files; empty when the package is gone."""
        return list(Path(os.environ[self.root]).glob(self.program))


# One program in a zip each. WinGet unpacks and links it itself, so no installer
# runs that could ask for administrator rights.
SD: Final = RealPackage("chmln.sd", "1.0.0", "Microsoft/WinGet/Packages/chmln.sd_*/**/sd.exe")
HYPERFINE: Final = RealPackage(
    "sharkdp.hyperfine",
    "1.19.0",
    "Microsoft/WinGet/Packages/sharkdp.hyperfine_*/**/hyperfine.exe",
)
# A setup program with a per-user installer. It could still ask for administrator rights.
SETUP: Final = RealPackage("WinMerge.WinMerge", "2.16.58.2", "Programs/WinMerge/WinMergeU.exe")
# A per-machine MSI: it needs administrator rights, so it goes through the broker.
ADMIN: Final = RealPackage(
    "WinDirStat.WinDirStat", "2.8.0", "WinDirStat/WinDirStat*.exe", "PROGRAMFILES"
)


class Winget:
    """``winget.exe``, run directly."""

    @staticmethod
    def run(*arguments: str) -> subprocess.CompletedProcess[str]:
        """Run ``winget`` and capture what it prints."""
        program = shutil.which("winget")
        assert program is not None, "winget.exe is on PATH"
        return subprocess.run(  # noqa: S603 - winget from PATH with this module's arguments
            [program, *arguments, "--disable-interactivity"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=TIMEOUT, check=False,
        )  # fmt: skip

    @staticmethod
    def version(package: RealPackage) -> str | None:
        """The installed version, or None when the package is not installed."""
        done = Winget.run("list", "--exact", "--id", package.id, "--source", "winget")
        for line in done.stdout.splitlines():
            words = line.split()
            if package.id in words:
                return words[words.index(package.id) + 1]
        return None

    @staticmethod
    def install_old(package: RealPackage) -> None:
        """Install the older version, so there is something to upgrade."""
        done = Winget.run(
            "install", "--exact", "--id", package.id, "--version", package.old,
            "--source", "winget", "--scope", "user", "--silent",
            "--accept-package-agreements", "--accept-source-agreements",
        )  # fmt: skip
        assert done.returncode == 0, done.stdout
        found = Winget.version(package)
        assert found == package.old, f"{package.id} {package.old} installed as {found}"

    @staticmethod
    def remove(package: RealPackage) -> None:
        """Remove what a failed test left; quiet when there is nothing."""
        Winget.run("pin", "remove", "--exact", "--id", package.id, "--source", "winget")
        if Winget.version(package) is not None:
            Winget.run("uninstall", "--exact", "--id", package.id, "--source", "winget", "--silent")


@dataclass(frozen=True, slots=True)
class PcState:
    """The packages and pins on this PC, to prove that a test changed only its own."""

    ids: frozenset[str]
    pins: frozenset[Pin]

    @classmethod
    def read(cls) -> PcState:
        """Read the ids Wingbay lists and WinGet's pins."""
        done = Wingbay.run("list", "--json")
        assert done.returncode == 0, done.stderr
        return cls(
            frozenset(row["id"] for row in json.loads(done.stdout)), frozenset(WingetPins().pins())
        )


class Wingbay:
    """This checkout's command line, in a process of its own as a user runs it."""

    @staticmethod
    def run(*arguments: str) -> subprocess.CompletedProcess[str]:
        """Run ``wingbay`` without a terminal and capture what it prints."""
        return subprocess.run(  # noqa: S603 - this checkout
            [sys.executable, "-m", "wingbay", *arguments],
            env=os.environ | {"PYTHONUTF8": "1"}, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", timeout=TIMEOUT * 2, check=False,
        )  # fmt: skip

    @staticmethod
    def listed(package: RealPackage) -> dict[str, str | None]:
        """The package's row in ``wingbay list``."""
        done = Wingbay.run("list", "--json")
        assert done.returncode == 0, done.stderr
        rows: dict[str, dict[str, str | None]] = {}
        for row in json.loads(done.stdout):
            rows[str(row["id"])] = {str(key): row[key] for key in ("installed", "available")}
        assert package.id in rows, f"{package.id} is not among {sorted(rows)}"
        return rows[package.id]

    @staticmethod
    def change(action: str, package: RealPackage, *options: str, prompts: int = 0) -> list[str]:
        """Run a change that must succeed; return the status of each step.

        The plan is checked first. A plan with another package, or with more UAC
        prompts than the test expects, never runs: nobody may be there to answer.
        """
        planned = Wingbay.run(action, package.id, "--dry-run", "--json")
        assert planned.returncode == 0, planned.stdout + planned.stderr
        plan = json.loads(planned.stdout)
        assert [item["id"] for item in plan["items"]] == [package.id], planned.stdout
        assert plan["prompts"] == prompts, planned.stdout
        arguments = [action, package.id, *options]
        done = Wingbay.run(*arguments, "--yes", "--json")
        assert done.returncode == 0, done.stdout + done.stderr
        return [str(row["status"]) for row in json.loads(done.stdout)["results"]]
