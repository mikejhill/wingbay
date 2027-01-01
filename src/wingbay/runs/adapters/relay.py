"""Follow one winget run: its console output, its diagnostic log, and its phases.

Both routes use this: the user route reads ``winget.exe`` directly and the
admin route receives the same bytes from the broker over its pipe. Output is
relayed as it arrives: winget's console lines, the highlights of the
diagnostic log WinGet writes for the operation, phase timings, and a
heartbeat while a phase is silent, which names the installer's current step
or, without one, the processes WinGet is waiting for.
"""

from __future__ import annotations

import contextlib
import glob
import os
import re
import tempfile
import time
from collections import Counter, deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from wingbay.planning import PlanItem
from wingbay.runs.adapters.installer_progress import InstallerTail
from wingbay.runs.core.models import Echo, ItemResult, ItemStatus, Progress, ProgressSink
from wingbay.shared import DisplayText, Duration, ExitCodes, OutputDecoder

HEARTBEAT_SECONDS: Final = 15.0
TICK_SECONDS: Final = 1.0
OUTPUT_LINES: Final = 400
# Progress bars redraw many times a second; relay one frame per interval.
PROGRESS_INTERVAL: Final = 2.0
SPINNER: Final = re.compile(r"^[\s\-\\|/]*$")
PROGRESS_BAR: Final = re.compile(r"[█▒]")
# A bare "1.00 MB / 2.00 MB" or "42%" line, matched whole.
PROGRESS_TEXT: Final = re.compile(r"\s*(?:[\d.]+\s*[KMG]?B\s*/\s*[\d.]+\s*[KMG]?B|\d{1,3}%)\s*")
INSTALLER_EXIT: Final = re.compile(r"exit code:?\s*(0x[0-9a-f]+|-?\d+)", re.IGNORECASE)
# WinGet's own codes start 0x8A15; an "installer" exit code in that range is WinGet's.
WINGET_FACILITY: Final = 0x8A150000
# Harmless WinGet diagnostics, such as one LogHr pair per MSIX package an
# uninstall enumerates, and the license notice WinGet repeats for every package:
# the run log keeps them, the screen does not.
NOISE: Final = re.compile(
    r"\bLogHr\(\d+\)|exception thrown when getting DisplayName|Timeout creating winget window|"
    r"^This application is licensed to you by its owner|^Microsoft is not responsible for, nor",
    re.IGNORECASE,
)
# The heartbeat shows on screen every interval but reaches the logs at these
# growing gaps, and whenever the processes or the installer step it names change.
LOGGED_HEARTBEATS: Final = (15.0, 30.0, 60.0, 120.0, 300.0)
STARTING: Final = "Starting"
INSTALLING: Final = "Installer running"
# The last line of an item: how its WinGet command ended.
FINISHED: Final = "WinGet finished in {time}"
STOPPED: Final = "WinGet stopped after {time}"
LEFT: Final = "Stopped waiting for WinGet after {time}"
# WinGet's log line for a program it starts.
LAUNCH: Final = "WinGet log: Starting: "
PHASES: Final = (
    (re.compile(r"^Downloading\b"), "Downloading"),
    (re.compile(r"verified installer hash", re.IGNORECASE), "Download verified"),
    (re.compile(r"^Extracting\b"), "Extracting"),
    (re.compile(r"^Starting package (?:install|uninstall)", re.IGNORECASE), INSTALLING),
    (re.compile(r"^Successfully (?:installed|uninstalled)", re.IGNORECASE), "Finished"),
    (re.compile(r"failed", re.IGNORECASE), "Failed"),
)
# How the heartbeat says a phase goes on; any other phase reads as still working.
STILL: Final = {
    STARTING: "Still starting",
    "Downloading": "Still downloading",
    "Download verified": "Still preparing the installer",
    "Extracting": "Still extracting",
    INSTALLING: "Installer still running",
}
# What to call a finished phase when its time is worth a line.
TOOK: Final = {"Downloading": "Download", "Extracting": "Extraction", INSTALLING: "Installer"}
# winget itself and the console hosts Windows starts for it; naming them explains nothing.
HOST_PROCESSES: Final = frozenset({"winget.exe", "conhost.exe", "openconsole.exe"})
# The most programs a heartbeat names.
NAMED_PROGRAMS: Final = 4
# Recent WinGet versions write a level such as <I>; 1.11 writes none.
LOG_LINE: Final = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3} (?:<(?P<level>[A-Z])> )?(?P<text>.*)$"
)
LOG_KEYWORDS: Final = re.compile(
    r"download|installer|install |uninstall|hash|exit code|reboot|restart|msi|extract|"
    r"archive|portable|elevat|arp |shortcut|symlink|dependenc|starting: '",
    re.IGNORECASE,
)
# Routine log lines: WinGet's own source refresh, and what the console lines already say.
LOG_ROUTINE: Final = re.compile(
    r"Reading MSI UpgradeCodes|\bmotw\b|renamed downloaded installer|Opening database|"
    r"Installer hash verified|Download completed|changes to ARP|Removing installer|"
    r"trust validation of|trust info validation|Downloading to path|downloading from url|"
    r"pinning database|Installer args:|Download hash:|temp download path|download headers:",
    re.IGNORECASE,
)
# The component that wrote a log line, such as ``[CLI ]``.
LOG_CHANNEL: Final = re.compile(r"^\[[A-Z0-9]+\s*\]\s*")
LOG_PREFIX: Final = {"E": "WinGet error", "W": "WinGet warning", "I": "WinGet log"}

# WinGet writes one diagnostic log per winget.exe process here (packaged installs).
WINGET_PACKAGE: Final = "Microsoft.DesktopAppInstaller_8wekyb3d8bbwe"
LOG_GLOB: Final = "WinGet-*.log"
# How much of a log's start to read for its command line; it is in the header.
LOG_HEADER_BYTES: Final = 16_384
# Logs older than the item's start by more than this are never its log.
LOG_CLOCK_SLACK: Final = 2.0
COMMAND_LINE: Final = re.compile(r"Command line Args: (?P<args>.*)$", re.MULTILINE)
# Header lines every log starts with; the run already shows what they say.
LOG_HEADER: Final = re.compile(
    r"\A\[CORE\] (?:WinGet, version|Process:|OS:|Command line Args:|Package:)"
)


@dataclass(slots=True)
class ConsoleLines:
    """Split winget's console stream into lines worth reading.

    Spinner frames are dropped and progress-bar redraws are thinned to one
    frame per ``interval`` seconds.
    """

    clock: Callable[[], float] = time.monotonic
    interval: float = PROGRESS_INTERVAL
    _buffer: bytes = b""
    _last_progress: float = field(default=-1e9)

    def feed(self, chunk: bytes) -> list[str]:
        """Add bytes and return the complete lines they finish."""
        self._buffer += chunk
        parts = re.split(rb"\r\n|\r|\n", self._buffer)
        self._buffer = parts.pop()
        return self._keep(parts)

    def flush(self) -> list[str]:
        """Return whatever is left at the end of the stream."""
        rest, self._buffer = self._buffer, b""
        return self._keep([rest]) if rest else []

    def _keep(self, parts: Sequence[bytes]) -> list[str]:
        lines: list[str] = []
        for part in parts:
            text = DisplayText.clean(OutputDecoder.decode(part)).strip()
            if SPINNER.fullmatch(text):
                continue
            if PROGRESS_BAR.search(text) or PROGRESS_TEXT.fullmatch(text):
                now = self.clock()
                if now - self._last_progress < self.interval:
                    continue
                self._last_progress = now
                text = " ".join(text.replace("█", "").replace("▒", "").split()) or text
            lines.append(text)
        return lines


@dataclass(slots=True)
class LogTail:
    """Follow the diagnostic log winget writes for one operation."""

    path: Path
    _offset: int = 0
    _partial: bytes = b""

    def read(self) -> list[str]:
        """Return the highlights of lines written since the last read."""
        try:
            with self.path.open("rb") as handle:
                handle.seek(self._offset)
                data = handle.read()
        except OSError:
            return []
        self._offset += len(data)
        data = self._partial + data
        lines = data.split(b"\n")
        self._partial = lines.pop()
        return [
            h for line in lines if (h := self.highlight(OutputDecoder.decode(line))) is not None
        ]

    @staticmethod
    def highlight(line: str) -> str | None:
        """Return a log line worth showing, in plain words, or None to skip it.

        Nothing is lost: the item's full log ends with WinGet's whole log.
        """
        match = LOG_LINE.match(line.strip())
        if match is None:
            return None
        level, text = match.group("level") or "I", match.group("text").strip()
        if LOG_HEADER.match(text):
            return None
        routine = LOG_KEYWORDS.search(text) is None or LOG_ROUTINE.search(text) is not None
        if level in {"E", "W"} or (level == "I" and not routine):
            words = LOG_CHANNEL.sub("", text)
            return DisplayText.clean(f"{LOG_PREFIX[level]}: {words}", limit=400)
        return None


@dataclass(slots=True)
class RunWatch:
    """Track phases, their durations, and silence for the heartbeat."""

    clock: Callable[[], float] = time.monotonic
    phase: str = STARTING
    started: float = 0.0
    phase_started: float = 0.0
    last_output: float = 0.0
    # When the logs last kept a heartbeat, how many they kept in this phase,
    # and the processes it named.
    logged_at: float = 0.0
    logged_count: int = 0
    logged_names: tuple[str, ...] = ()
    logged_step: str | None = None

    def begin(self) -> None:
        """Start the clocks."""
        self.started = self.phase_started = self.last_output = self.logged_at = self.clock()

    def saw(self, line: str) -> list[str]:
        """Note an output line; return what to say about a phase it ends."""
        now = self.clock()
        self.last_output = now
        for pattern, phase in PHASES:
            if pattern.search(line) and phase != self.phase:
                name = TOOK.get(self.phase)
                took = Duration.text(now - self.phase_started)
                self.phase, self.phase_started = phase, now
                self.logged_at, self.logged_count = now, 0
                return [] if name is None else [f"{name} took {took}"]
        return []

    def silent_for(self) -> float:
        """Seconds since the last output line or heartbeat."""
        return self.clock() - self.last_output

    def heartbeat(self, processes: Sequence[tuple[str, int]]) -> str:
        """A line saying what is still going on."""
        return self.beat(processes)[0]

    def beat(
        self,
        processes: Sequence[tuple[str, int]],
        *,
        step: str | None = None,
        status: str | None = None,
    ) -> tuple[str, bool]:
        """A heartbeat line, and whether the logs keep it.

        ``status`` is what the installer's log says of its progress, and ``step``
        the current step in it. The logs keep a line at growing gaps
        (``LOGGED_HEARTBEATS``) and whenever the named processes or the step
        change; the screen shows every one.
        """
        now = self.clock()
        names = tuple(
            sorted({n.casefold() for n, _ in processes if n.casefold() not in HOST_PROCESSES})
        )
        gap = LOGGED_HEARTBEATS[min(self.logged_count, len(LOGGED_HEARTBEATS) - 1)]
        changed = names != self.logged_names or step != self.logged_step
        logged = changed or now - self.logged_at >= gap
        if logged:
            self.logged_at, self.logged_names, self.logged_step = now, names, step
            self.logged_count += 1
        # A known step says more than the process WinGet waits for.
        text = self._beat_text(now, () if step is not None else processes)
        if status is not None:
            text += f"{'; ' if ': ' in text else ': '}{status}"
        return text, logged

    def _beat_text(self, now: float, processes: Sequence[tuple[str, int]]) -> str:
        self.last_output = now
        text = (
            f"{STILL.get(self.phase, 'Still working')} ({Duration.text(now - self.phase_started)})"
        )
        named = self._programs(processes)
        return f"{text}: {named}" if named else text

    @staticmethod
    def _programs(processes: Sequence[tuple[str, int]]) -> str:
        """The programs WinGet waits for, each once, such as ``setup.exe, updater.exe x2``."""
        counts = Counter(name for name, _ in processes if name.casefold() not in HOST_PROCESSES)
        named = [n if count == 1 else f"{n} x{count}" for n, count in counts.items()]
        more = len(named) - NAMED_PROGRAMS
        return ", ".join(named[:NAMED_PROGRAMS]) + (f", and {more} more" if more > 0 else "")

    def total(self) -> str:
        """The elapsed time since the start."""
        return Duration.text(self.clock() - self.started)


@dataclass(frozen=True, slots=True)
class WingetLogs:
    """Find the diagnostic log WinGet wrote for one command.

    winget.exe ignores ``--log`` for its own log (that flag only reaches
    installers that take a log path) and always writes
    ``WinGet-<time>.log`` to its DiagOutputDir. The log names its command
    line in the header, which identifies the item's log among the others.
    An elevated winget.exe writes it to ``elevated`` instead, in the
    temporary folder.
    """

    folder: Path
    elevated: Path | None = None

    @classmethod
    def default(cls) -> WingetLogs:
        """The DiagOutputDir of the packaged WinGet for the current user."""
        local = os.environ.get("LOCALAPPDATA", "")
        return cls(
            Path(local) / "Packages" / WINGET_PACKAGE / "LocalState" / "DiagOutputDir",
            elevated=InstallerLog.folder(),
        )

    @staticmethod
    def marker(item: PlanItem) -> re.Pattern[str]:
        """Match the command line of ``item``'s winget run, on either route."""
        return WingetLogs.marker_for(str(item.action), item.package.id)

    @staticmethod
    def marker_for(action: str, package_id: str) -> re.Pattern[str]:
        """Match a winget command line that runs ``action`` on exactly ``package_id``."""
        words = f"{action} --exact --id {package_id}"
        return re.compile(rf"(?:^|\s){re.escape(words)}(?:\s|$)", re.IGNORECASE)

    def find(self, marker: re.Pattern[str], since: float) -> Path | None:
        """Return the newest log written since ``since`` whose command line matches."""
        candidates: list[tuple[float, Path]] = []
        for folder in (self.folder, self.elevated):
            if folder is None:
                continue
            with contextlib.suppress(OSError):
                candidates += [
                    (stat.st_mtime, path)
                    for path in folder.glob(LOG_GLOB)
                    if (stat := path.stat()).st_mtime >= since - LOG_CLOCK_SLACK
                ]
        for _, path in sorted(candidates, reverse=True):
            try:
                with path.open("rb") as handle:
                    header = OutputDecoder.decode(handle.read(LOG_HEADER_BYTES))
            except OSError:
                continue
            match = COMMAND_LINE.search(header)
            if match is not None and marker.search(match.group("args").strip()):
                return path
        return None


@dataclass(slots=True)
class DiagnosticTail:
    """Follow the item's diagnostic log once WinGet has created it."""

    logs: WingetLogs
    marker: re.Pattern[str]
    since: float
    _tail: LogTail | None = None

    @property
    def path(self) -> Path | None:
        """The log, once found."""
        return self._tail.path if self._tail is not None else None

    def read(self) -> list[str]:
        """Return the highlights written since the last read."""
        if self._tail is None:
            found = self.logs.find(self.marker, self.since)
            if found is None:
                return []
            self._tail = LogTail(found)
        return self._tail.read()


class ItemRelay:
    """Turn one winget run's bytes and silences into progress lines."""

    def __init__(  # noqa: PLR0913 - every argument is one injectable part of the relay
        self,
        seq: int,
        progress: ProgressSink,
        *,
        tail: DiagnosticTail | None = None,
        installer: InstallerTail | None = None,
        heartbeat: float = HEARTBEAT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        processes: Callable[[], list[tuple[str, int]]] = list,
    ) -> None:
        self._seq = seq
        self._progress = progress
        self._tail = tail
        self._installer = installer
        self._detail = ""
        self._heartbeat = heartbeat
        self._processes = processes
        self._console = ConsoleLines(clock=clock)
        self._watch = RunWatch(clock=clock)
        self._recent: deque[str] = deque(maxlen=OUTPUT_LINES)
        # The log's last lines said WinGet started a program.
        self._launched = False
        self._watch.begin()

    def interrupted(self, *, ended: bool = True) -> ItemResult:
        """The result of an item interrupted early; ``ended`` is False if WinGet may go on."""
        before = self._watch.phase == INSTALLING
        lines = self.finish(STOPPED if ended else LEFT)
        # WinGet may have started a program between the last output and its end.
        started = before or self._watch.phase == INSTALLING or self._launched
        detail = (
            "the installer had already started and may still finish"
            if started
            else "the installer had not started"
        )
        return ItemResult(
            self._seq,
            ItemStatus.FAILED,
            message=f"interrupted; {detail}",
            output="\n".join(lines),
            winget_log=self.log_path,
        )

    @property
    def log_path(self) -> str | None:
        """The diagnostic log, once found."""
        path = self._tail.path if self._tail is not None else None
        return str(path) if path is not None else None

    def emit(self, line: str, echo: Echo = Echo.ALL) -> None:
        """Relay one line and keep it for the result; harmless noise reaches the run log only."""
        if NOISE.search(line):
            echo = Echo.LOG
        if echo is Echo.ALL:
            self._recent.append(line)
        self._progress(Progress(self._seq, ItemStatus.RUNNING, output=line, echo=echo))

    def feed(self, chunk: bytes) -> None:
        """Relay the console lines ``chunk`` completes, with phase changes."""
        self._follow()
        self._lines(self._console.feed(chunk))

    def poll(self) -> None:
        """Relay new log highlights, and a heartbeat after a long silence."""
        for line in self._tail.read() if self._tail is not None else []:
            self.emit(line)
        self._follow()
        if self._watch.silent_for() >= self._heartbeat:
            follows = self._watch.phase == INSTALLING and self._installer is not None
            line, logged = self._watch.beat(
                self._processes(),
                step=self._installer.words if follows else None,
                status=self._installer.status() if follows else None,
            )
            self.emit(line, Echo.ALL if logged else Echo.SCREEN)

    def finish(self, ending: str = FINISHED) -> list[str]:
        """Relay what is left and how WinGet ended; return the last lines for the result."""
        self._lines(self._console.flush())
        for line in self._tail.read() if self._tail is not None else []:
            self._launched = self._launched or LAUNCH in line
            self.emit(line)
        self.emit(ending.format(time=self._watch.total()))
        return list(self._recent)

    def _follow(self) -> None:
        """While the installer runs, relay what its log says and show its current step."""
        if self._installer is None or self._watch.phase != INSTALLING:
            return
        for line in self._installer.read():
            self.emit(line)
        words = self._installer.words
        detail = f"Installer {words}" if words is not None else INSTALLING
        if detail != self._detail:
            self._detail = detail
            # The heartbeat and the slow steps reach the logs; every step would flood them.
            self._progress(Progress(self._seq, ItemStatus.RUNNING, detail, echo=Echo.SCREEN))

    def _lines(self, lines: Sequence[str]) -> None:
        for line in lines:
            before = self._watch.phase
            for note in self._watch.saw(line):
                self.emit(note)
            if self._watch.phase != before:
                self._detail = self._watch.phase
                self._progress(Progress(self._seq, ItemStatus.RUNNING, self._detail))
            self.emit(line)


class InstallerLog:
    """Why an installer failed, read from its own log (Inno Setup and Windows Installer)."""

    # Read at most this much of the end of the log; the reason is near the end.
    TAIL_BYTES: Final = 256 * 1024
    INNO_BOX: Final = re.compile(r"Defaulting to \w+ for suppressed message box[^:]*:\s*(.*)")
    INNO_PROCESS: Final = re.compile(r"^\s*(\S.*?\(PID \d+\))\s*$")
    INNO_USERS: Final = re.compile(r"The following process\(es\) use (.+?):\s*$")
    MSI_ERROR: Final = re.compile(r"(?:Product: .*? -- )?(Error \d{4}\.\s*.+)")
    MSI_IN_USE: Final = re.compile(
        r"RESTART MANAGER: Detected that application with id (\d+), friendly name '([^']+)'"
    )

    @staticmethod
    def folder() -> Path:
        """Where WinGet has installers log by default, and logs itself when elevated."""
        return Path(tempfile.gettempdir()) / "WinGet" / "defaultState"

    @staticmethod
    def find(package_id: str, since: float, folder: Path | None = None) -> str | None:
        """The installer log WinGet wrote for ``package_id`` since ``since``, newest first.

        Without a log path of its own, WinGet has the installer write to
        ``WinGet/defaultState/<id>.<version>-<time>.log`` in the temporary folder.
        """
        root = folder or InstallerLog.folder()
        try:
            logs = [
                (entry.stat().st_mtime, entry)
                for entry in root.glob(f"{glob.escape(package_id)}.*.log")
                if entry.is_file()
            ]
        except OSError:
            return None
        recent = [(mtime, entry) for mtime, entry in logs if mtime >= since - 1]
        return str(max(recent)[1]) if recent else None

    @classmethod
    def reason(cls, path: str | None) -> str | None:
        """The installer's own reason for failing, or None when its log does not say."""
        if path is None:
            return None
        lines = cls._lines(Path(path))
        return cls._inno(lines) or cls._msi(lines)

    @classmethod
    def _lines(cls, path: Path) -> list[str]:
        try:
            with path.open("rb") as file:
                size = file.seek(0, 2)
                file.seek(max(0, size - cls.TAIL_BYTES))
                data = file.read()
        except OSError:
            return []
        if data.startswith(b"\xff\xfe") or data[1:2] == b"\x00":
            text = data.decode("utf-16-le", errors="replace")
        else:
            text = data.decode("utf-8-sig", errors="replace")
        return text.splitlines()

    @classmethod
    def _inno(cls, lines: list[str]) -> str | None:
        """Inno Setup logs the text of each message box that /SUPPRESSMSGBOXES answered."""
        for index in range(len(lines) - 1, -1, -1):
            if (match := cls.INNO_BOX.search(lines[index])) is None:
                continue
            body = [match.group(1), *cls._continued(lines[index + 1 :])]
            users = next((m.group(1) for line in body if (m := cls.INNO_USERS.search(line))), None)
            processes = [m.group(1) for line in body if (m := cls.INNO_PROCESS.match(line))]
            if users is not None and processes:
                return f"programs using {users} must close first: {', '.join(processes)}"
            return DisplayText.clean(" ".join(part.strip() for part in body if part.strip()))
        return None

    @staticmethod
    def _continued(lines: list[str]) -> list[str]:
        """The indented lines that continue one Inno log entry."""
        body: list[str] = []
        for line in lines:
            if line[:1] not in {" ", "\t"} and line.strip():
                break
            body.append(line)
        return body

    @classmethod
    def _msi(cls, lines: list[str]) -> str | None:
        """Windows Installer logs numbered errors and what Restart Manager found in use."""
        in_use = list(
            dict.fromkeys(m.group(2) for line in lines if (m := cls.MSI_IN_USE.search(line)))
        )
        error = next(
            (m.group(1) for line in reversed(lines) if (m := cls.MSI_ERROR.search(line))), None
        )
        parts = []
        if error is not None:
            parts.append(DisplayText.clean(error, limit=300))
        if in_use:
            parts.append(f"files in use by {', '.join(in_use)}")
        return "; ".join(parts) or None


class RunOutcome:
    """Map winget's exit code, and the installer's when it printed one, to a result."""

    @staticmethod
    def result(  # noqa: PLR0913 - the parts of one finished run
        seq: int,
        code: int,
        lines: Sequence[str],
        *,
        winget_log: str | None = None,
        installer_log: str | None = None,
        reboot: bool = False,
    ) -> ItemResult:
        """Return the item result for a finished winget run."""
        output = "\n".join(lines)
        if ExitCodes.is_success(code):
            return ItemResult(
                seq,
                ItemStatus.SUCCEEDED,
                exit_code=code,
                reboot_required=reboot or ExitCodes.needs_reboot(code),
                output=output,
                winget_log=winget_log,
                installer_log=installer_log,
            )
        installer = RunOutcome.installer_code(lines)
        message = f"winget exited with {ExitCodes.describe(code)}"
        if installer is not None:
            message += f"; installer exit code {ExitCodes.describe(installer)}"
        if (reason := InstallerLog.reason(installer_log)) is not None:
            message += f"; the installer says: {reason}"
        if (hint := FailureHints.of(installer, lines)) is not None:
            message += f"; {hint}"
        return ItemResult(
            seq,
            ItemStatus.FAILED,
            exit_code=installer if installer is not None else code,
            message=message,
            reboot_required=ExitCodes.unsigned(code) == ExitCodes.REBOOT_FAILED,
            output=output,
            winget_log=winget_log,
            installer_log=installer_log,
        )

    @staticmethod
    def installer_code(lines: Sequence[str]) -> int | None:
        """The installer's or uninstaller's own exit code, when winget printed it.

        WinGet also prints its own codes, such as 0x8A150003, as an installer
        exit code, and 0 when the installer never ran; neither is the installer's.
        """
        for line in reversed(lines):
            low = line.lower()
            if ("installer" in low or "uninstall" in low) and (
                match := INSTALLER_EXIT.search(line)
            ):
                value = int(match.group(1), 0)
                if value == 0 or ExitCodes.unsigned(value) & 0xFFFF0000 == WINGET_FACILITY:
                    return None
                return value
        return None


class FailureHints:
    """What a failure's output suggests, said as likely rather than certain."""

    ACCESS_DENIED: Final = re.compile(r"remove_all: Access is denied", re.IGNORECASE)
    # Installers that look for their running app before they stop.
    PROCESS_CHECK: Final = re.compile(r"\b(?:tasklist|findstr)\.exe\b", re.IGNORECASE)
    PORTABLE_FAILED: Final = 0x8A150052

    @classmethod
    def of(cls, installer: int | None, lines: Sequence[str]) -> str | None:
        """A plain hint for the failure, or None when the output suggests nothing."""
        text = "\n".join(lines)
        if cls.ACCESS_DENIED.search(text):
            return (
                "WinGet could not remove the old version's folder, probably because a "
                "program from it is still running. WinGet may already have removed its "
                "command link, so the old install may be incomplete: close the program "
                "and run the upgrade again"
            )
        if installer is not None and cls.PROCESS_CHECK.search(text):
            return (
                "the installer checked the running programs just before it stopped, so "
                "the app may still be open: close it and try again"
            )
        return None
