"""Follow an installer's own log while it runs, and say in plain words what it is doing.

WinGet prints nothing between starting an installer and its end. A Windows
Installer (MSI) log names each action as it starts and ends, so the innermost
open action is the current step. Other logs only show that the installer is
still writing. Both routes can read the log unelevated while it is written.
"""

from __future__ import annotations

import codecs
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from wingbay.shared import DisplayText, Duration

# Read at most this much per poll, so a large log cannot hold the run up.
READ_BYTES: Final = 1024 * 1024
# A step that took at least this long is worth a line of its own when it ends.
LONG_STEP_SECONDS: Final = 15.0
# A log that changed this recently is still growing.
RECENT_SECONDS: Final = 5.0
UTF16_BOMS: Final = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
ACTION_STARTED: Final = re.compile(r"^Action start \d{1,2}:\d{2}:\d{2}: (?P<name>.+?)\.\s*$")
ACTION_ENDED: Final = re.compile(r"^Action ended \d{1,2}:\d{2}:\d{2}: (?P<name>.+?)\. Return value")
FILE_IN_USE: Final = re.compile(
    r"being held in use by the following process: Name: (?P<name>.+?), Id: \d+"
)
# The whole installation, which holds every other action.
WHOLE: Final = "INSTALL"
REMOVE_OLD: Final = "RemoveExistingProducts"
# Windows Installer's standard actions, in plain words. Any other action is the package's own.
STEPS: Final[Mapping[str, str]] = {
    "AppSearch": "looking for earlier versions",
    "BindImage": "copying files",
    "CCPSearch": "checking that it can run here",
    "CostFinalize": "working out the disk space it needs",
    "CostInitialize": "working out the disk space it needs",
    "CreateFolders": "creating folders",
    "CreateShortcuts": "creating shortcuts",
    "DeleteServices": "removing services",
    "DuplicateFiles": "copying files",
    "FileCost": "working out the disk space it needs",
    "FindRelatedProducts": "looking for earlier versions",
    "InstallExecute": "applying the changes",
    "InstallExecuteAgain": "applying the changes",
    "InstallFiles": "copying files",
    "InstallFinalize": "applying the changes",
    "InstallInitialize": "preparing the changes",
    "InstallServices": "installing services",
    "InstallValidate": "checking which files are in use",
    "LaunchConditions": "checking that it can run here",
    "MigrateFeatureStates": "looking for earlier versions",
    "MoveFiles": "copying files",
    "MsiPublishAssemblies": "registering components",
    "MsiUnpublishAssemblies": "registering components",
    "PatchFiles": "copying files",
    "ProcessComponents": "preparing the changes",
    "PublishComponents": "registering the program",
    "PublishFeatures": "registering the program",
    "PublishProduct": "registering the program",
    "RMCCPSearch": "checking that it can run here",
    "RegisterClassInfo": "registering components",
    "RegisterComPlus": "registering components",
    "RegisterExtensionInfo": "registering components",
    "RegisterFonts": "registering components",
    "RegisterMIMEInfo": "registering components",
    "RegisterProduct": "registering the program",
    "RegisterProgIdInfo": "registering components",
    "RegisterTypeLibraries": "registering components",
    "RegisterUser": "registering the program",
    "RemoveDuplicateFiles": "removing files",
    "RemoveEnvironmentStrings": "updating environment variables",
    REMOVE_OLD: "removing the old version",
    "RemoveFiles": "removing files",
    "RemoveFolders": "removing files",
    "RemoveIniValues": "updating the registry",
    "RemoveRegistryValues": "updating the registry",
    "RemoveShortcuts": "removing shortcuts",
    "SelfRegModules": "registering components",
    "SelfUnregModules": "registering components",
    "StartServices": "starting services",
    "StopServices": "stopping services",
    "UnpublishComponents": "registering the program",
    "UnpublishFeatures": "registering the program",
    "UnregisterClassInfo": "registering components",
    "UnregisterComPlus": "registering components",
    "UnregisterExtensionInfo": "registering components",
    "UnregisterFonts": "registering components",
    "UnregisterMIMEInfo": "registering components",
    "UnregisterProgIdInfo": "registering components",
    "UnregisterTypeLibraries": "registering components",
    "ValidateProductID": "checking that it can run here",
    "WriteEnvironmentStrings": "updating environment variables",
    "WriteIniValues": "updating the registry",
    "WriteRegistryValues": "updating the registry",
}


@dataclass(slots=True)
class OpenAction:
    """A Windows Installer action that has started and not ended."""

    name: str
    since: float
    # How much of its time lines about steps inside it already told.
    told: float = 0.0


@dataclass(slots=True)
class MsiActions:
    """The open actions of a Windows Installer log, outermost first.

    Actions nest: removing the old version runs a second whole installation
    sequence inside ``RemoveExistingProducts``.
    """

    clock: Callable[[], float]
    _open: list[OpenAction] = field(default_factory=list[OpenAction])
    _in_use: set[str] = field(default_factory=set[str])

    def saw(self, line: str) -> str | None:
        """Note one log line; return what to say about it, if anything."""
        if (match := ACTION_STARTED.match(line)) is not None:
            self._open.append(OpenAction(match["name"], self.clock()))
            return None
        if (match := ACTION_ENDED.match(line)) is not None:
            return self._ended(match["name"])
        if (match := FILE_IN_USE.search(line)) is not None and match["name"] not in self._in_use:
            self._in_use.add(match["name"])
            return f"Installer log: files in use by {match['name']}"
        return None

    @property
    def current(self) -> OpenAction | None:
        """The innermost open action, or None between actions."""
        if not self._open or self._open[-1].name == WHOLE:
            # Between the inner actions of a nested removal, the removal is the step.
            return next((a for a in reversed(self._open) if a.name != WHOLE), None)
        return self._open[-1]

    def words(self) -> str | None:
        """The current step in plain words, or None between actions."""
        action = self.current
        if action is None:
            return None
        text = self.describe(action.name)
        if action.name != REMOVE_OLD and any(a.name == REMOVE_OLD for a in self._open):
            return f"{STEPS[REMOVE_OLD]}, {text}"
        return text

    @staticmethod
    def describe(name: str) -> str:
        """An action in plain words; a package's own action goes by its name."""
        return STEPS.get(name, f"running a step of its own ({name})")

    @classmethod
    def _took(cls, name: str, seconds: float) -> str:
        """The line a long step leaves, with its name in the log."""
        words = cls.describe(name)
        text = f"Installer step took {Duration.text(seconds)}: {words}"
        return f"{text} ({name})" if name in STEPS else text

    def _ended(self, name: str) -> str | None:
        """Close ``name`` and anything open inside it; say so when it took long.

        A step whose time a step inside it explains leaves no line of its own.
        """
        for index in range(len(self._open) - 1, -1, -1):
            if self._open[index].name == name:
                action = self._open[index]
                del self._open[index:]
                took = self.clock() - action.since
                tell = name != WHOLE and took - action.told >= LONG_STEP_SECONDS
                if self._open:
                    self._open[-1].told += took if tell else action.told
                return self._took(name, took) if tell else None
        return None


class InstallerTail:
    """Read an installer's log as it grows. ``find`` returns its path once it exists."""

    def __init__(
        self, find: Callable[[], str | None], clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._find = find
        self._clock = clock
        self._path: Path | None = None
        self._changed = clock()
        self._restart()

    def read(self) -> list[str]:
        """Follow what was written since the last read; return the lines worth showing."""
        data = self._new_bytes()
        if not data:
            return []
        self._changed = self._clock()
        if self._decoder is None:
            encoding = "utf-16" if data.startswith(UTF16_BOMS) else "utf-8"
            self._decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
        *lines, self._partial = (self._partial + self._decoder.decode(data)).split("\n")
        notes = [self._actions.saw(line.rstrip("\r")) for line in lines]
        return [DisplayText.cell(note) for note in notes if note is not None]

    @property
    def words(self) -> str | None:
        """What the installer is doing now, or None when its log does not say."""
        words = self._actions.words()
        return DisplayText.cell(words) if words is not None else None

    def status(self) -> str | None:
        """What the heartbeat says about the installer, or None without a log."""
        action, words = self._actions.current, self.words
        now = self._clock()
        if action is not None and words is not None:
            return f"{words} for {Duration.text(now - action.since)}"
        if self._offset == 0:
            return None
        if now - self._changed < RECENT_SECONDS:
            return "its log is still growing"
        return f"its log last changed {Duration.text(now - self._changed)} ago"

    def _new_bytes(self) -> bytes:
        """The bytes added since the last read; empty when there are none or no log yet."""
        if self._path is None:
            found = self._find()
            if found is None:
                return b""
            self._path = Path(found)
        try:
            with self._path.open("rb") as handle:
                if handle.seek(0, 2) < self._offset:
                    self._restart()  # a retried installer starts its log again
                handle.seek(self._offset)
                data = handle.read(READ_BYTES)
        except OSError:
            return b""
        if self._offset == 0 and len(data) < len(codecs.BOM_UTF16_LE):
            return b""  # too short to tell the encoding
        self._offset += len(data)
        return data

    def _restart(self) -> None:
        """Forget what was read, to read from the start."""
        self._offset = 0
        self._partial = ""
        self._decoder: codecs.IncrementalDecoder | None = None
        self._actions = MsiActions(self._clock)
