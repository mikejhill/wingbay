"""``wgb self-upgrade``: upgrade Wingbay in the terminal that asked for it (ADR-0027).

Windows does not let uv replace a program that is running, and the command that
runs this upgrade is one. Windows does let a running program's file be renamed,
so each launcher moves aside and a copy takes its place, which uv can replace.

uv replaces Wingbay's own modules while this code runs, so everything the rest
of the upgrade needs is imported before it starts. What follows the upgrade
runs the new version's command instead of code from this one.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from typing import TYPE_CHECKING, Final

from wingbay.runs import BrokerState, PortableProcesses, ProcessTree
from wingbay.self_upgrade.install import REPAIR, Install, InstallKind, PyPI

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from wingbay.self_upgrade.ports import Terminal

logger = logging.getLogger(__name__)

POLL_SECONDS: Final = 1.0
BROKER_COMMAND: Final = "wingbay broker install"
BROKER_ASK: Final = (
    "The broker changed in this version. Update it now? "
    "Windows will ask for administrator approval."
)


class Commands:
    """Run a program in this terminal, or read what it prints."""

    @staticmethod
    def run(command: Sequence[str]) -> int:
        """Run ``command`` with this terminal's input and output; return its exit code."""
        return subprocess.run(list(command), check=False).returncode  # noqa: S603 - own commands

    @staticmethod
    def read(command: Sequence[str]) -> str:
        """What ``command`` prints; empty when it fails."""
        done = subprocess.run(  # noqa: S603 - own commands
            list(command),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return done.stdout.strip() if done.returncode == 0 else ""


class OtherWindows:
    """Find Wingbay processes other than the ones that run this command."""

    @staticmethod
    def running(install: Install) -> list[str]:
        """``name (pid)`` of each process that runs from the tool folder or a launcher."""
        root = OtherWindows._key(str(install.prefix)) + os.sep
        launchers = {OtherWindows._key(str(item.installed)) for item in install.launchers()}
        # This command is a chain: the launcher, the tool's python.exe, and this process.
        own = {os.getpid(), *ProcessTree.ancestors(os.getpid())}
        found: list[str] = []
        for pid, path in PortableProcesses.processes():
            low = OtherWindows._key(path)
            if pid not in own and (low.startswith(root) or low in launchers):
                found.append(f"{os.path.basename(path)} ({pid})")  # noqa: PTH119 - a Windows path
        return found

    @staticmethod
    def _key(path: str) -> str:
        """``path`` with links and 8.3 short names resolved, so two spellings compare equal."""
        return os.path.normcase(os.path.realpath(path))


class SelfUpgrade:
    """Upgrade a uv tool install in place, then offer to update an outdated broker."""

    def __init__(  # noqa: PLR0913 - collaborators the tests replace
        self,
        install: Install,
        current: str,
        *,
        latest: Callable[[], str] = PyPI.latest,
        uv: Callable[[], str | None] = lambda: shutil.which("uv"),
        run: Callable[[Sequence[str]], int] = Commands.run,
        read: Callable[[Sequence[str]], str] = Commands.read,
        others: Callable[[Install], list[str]] = OtherWindows.running,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.install = install
        self.current = current
        self._latest = latest
        self._uv = uv
        self._run = run
        self._read = read
        self._others = others
        self._sleep = sleep

    def run(self, terminal: Terminal) -> bool:
        """Upgrade and return once it is done; False when Wingbay was not upgraded."""
        install = self.install
        if install.kind is not InstallKind.UV:
            return self._refuse(
                terminal,
                f"Wingbay is installed as a {install.kind.value}; it cannot upgrade itself.",
                install.upgrade_hint(),
            )
        try:
            latest = self._latest()
        except (OSError, ValueError, TypeError) as err:
            return self._refuse(terminal, f"Cannot check PyPI for a newer version: {err}")
        if not PyPI.newer(latest, self.current):
            problems = install.problems()
            terminal.say(f"Wingbay {self.current} is the newest version.", error=bool(problems))
            return self._refuse(terminal, *problems) if problems else True
        uv = self._uv()
        if uv is None:
            return self._refuse(terminal, "uv is not on PATH.", install.upgrade_hint())
        terminal.say(f"Upgrading Wingbay {self.current} to {latest}.")
        self._wait(terminal)
        return self._upgrade(terminal, uv)

    # Steps

    def _wait(self, terminal: Terminal) -> None:
        """Wait until every other Wingbay window has closed; never close one."""
        shown: list[str] = []
        while running := self._others(self.install):
            if running != shown:
                terminal.say(f"Waiting for other Wingbay windows to close: {', '.join(running)}")
                terminal.say("Close each one to continue. Ctrl+C cancels the upgrade.")
                shown = running
            self._sleep(POLL_SECONDS)

    def _upgrade(self, terminal: Terminal, uv: str) -> bool:
        """Run uv, check the result with the new command, and offer the broker update."""
        pinned = self.install.pinned()
        try:
            self.install.release_launchers()
            receipt = self.install.unpin()
        except OSError as err:
            return self._refuse(
                terminal,
                f"Cannot prepare Wingbay for the upgrade: {err}",
                self.install.upgrade_hint(),
            )
        if pinned is not None:
            terminal.say(f"uv had pinned Wingbay to {pinned}. This upgrade removes the pin.")
        upgraded = self._run([uv, "tool", "upgrade", "wingbay"]) == 0
        self.install.restore_launchers()
        self.install.sweep()

        launchers = self.install.launchers()
        wgb = str(launchers[0].installed) if launchers else None
        version = self._version(wgb) if wgb is not None else ""
        problems = self.install.problems()
        if not upgraded or version == self.current:
            self.install.repin(receipt)
        if wgb is None or not upgraded or not version or problems:
            return self._refuse(
                terminal,
                "The upgrade did not finish.",
                *(problems or [f"To repair it, close Wingbay, then run: {REPAIR}"]),
            )
        if version == self.current:
            return self._refuse(
                terminal,
                f"uv did not install a newer version; Wingbay is still {version}.",
                self.install.upgrade_hint(),
            )
        terminal.say(f"Wingbay is now {version}.")
        self._offer_broker(terminal, wgb)
        return True

    def _offer_broker(self, terminal: Terminal, wgb: str) -> None:
        """Offer to update an installed broker that no longer matches; never install a first one."""
        status = self._read([wgb, "broker", "status"])
        if BrokerState.HASH_MISMATCH.value not in status.casefold():
            return
        answer = terminal.ask(BROKER_ASK)
        if answer is None:
            terminal.say(f"The broker changed in this version. To update it, run: {BROKER_COMMAND}")
        elif not answer or self._run([wgb, "broker", "install"]) != 0:
            terminal.say(f"The broker was not updated. To update it later, run: {BROKER_COMMAND}")

    def _version(self, wgb: str) -> str:
        """The version the installed command reports; empty when it does not run."""
        try:
            return self._read([wgb, "--version"]).removeprefix("wingbay").strip()
        except OSError as err:
            logger.warning("Cannot run %s: %s", wgb, err)
            return ""

    @staticmethod
    def _refuse(terminal: Terminal, *lines: str) -> bool:
        """Say why Wingbay was not upgraded."""
        for line in lines:
            terminal.say(line, error=True)
        return False
