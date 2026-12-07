"""Run user-route items with ``winget.exe`` and relay its output live.

The run is the same command WinGBay shows and copies, plus the flags that keep
it silent and non-interactive. Output is streamed as it arrives: winget's own
console lines, the highlights of the diagnostic log it writes for the
operation, phase timings, and a heartbeat with the elapsed time and the
installer processes that are running while a phase is silent.
"""

from __future__ import annotations

import contextlib
import ctypes
import locale
import logging
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Final

from wingbay.core.commands import WingetCommand
from wingbay.core.ports import Progress, ProgressSink
from wingbay.models import DisplayText, ExitCodes, ItemResult, ItemStatus, PlanItem

logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS: Final = 15.0
TICK_SECONDS: Final = 1.0
CHUNK_BYTES: Final = 4096
OUTPUT_LINES: Final = 400
# Progress bars redraw many times a second; relay one frame per interval.
PROGRESS_INTERVAL: Final = 2.0
SPINNER: Final = re.compile(r"^[\s\-\\|/]*$")
PROGRESS_BAR: Final = re.compile(r"[█▒]")
# A bare "1.00 MB / 2.00 MB" or "42%" line, matched whole.
PROGRESS_TEXT: Final = re.compile(r"\s*(?:[\d.]+\s*[KMG]?B\s*/\s*[\d.]+\s*[KMG]?B|\d{1,3}%)\s*")
INSTALLER_EXIT: Final = re.compile(r"exit code:?\s*(-?\d+)", re.IGNORECASE)
PHASES: Final = (
    (re.compile(r"^Downloading\b"), "downloading"),
    (re.compile(r"verified installer hash", re.IGNORECASE), "verified"),
    (re.compile(r"^Extracting\b"), "extracting"),
    (re.compile(r"^Starting package (?:install|uninstall)", re.IGNORECASE), "installer running"),
    (re.compile(r"^Successfully (?:installed|uninstalled)", re.IGNORECASE), "finished"),
    (re.compile(r"failed", re.IGNORECASE), "failed"),
)
LOG_LINE: Final = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3} <(?P<level>[A-Z])> (?P<text>.*)$"
)
LOG_KEYWORDS: Final = re.compile(
    r"download|installer|install |uninstall|hash|exit code|reboot|restart|msi|extract|"
    r"archive|portable|elevat|arp |shortcut|symlink|dependenc",
    re.IGNORECASE,
)


class OutputDecoder:
    """Decode winget's console bytes: UTF-8 when valid, else the ANSI code page."""

    FALLBACK: Final = locale.getencoding()

    @classmethod
    def decode(cls, data: bytes) -> str:
        """Return ``data`` as text without ever raising."""
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode(cls.FALLBACK, errors="replace")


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
        """Return the part of a log line worth showing, or None to skip it."""
        match = LOG_LINE.match(line.strip())
        if match is None:
            return None
        level, text = match.group("level"), match.group("text").strip()
        if level in {"E", "W"} or (level == "I" and LOG_KEYWORDS.search(text)):
            return DisplayText.clean(f"log <{level}> {text}", limit=400)
        return None


class ProcessTree:
    """Find the processes a running winget started, such as an installer."""

    @staticmethod
    def descendants(pid: int) -> list[tuple[str, int]]:
        """Return ``(name, pid)`` for every descendant of ``pid``; empty off Windows."""
        if sys.platform != "win32":
            return []
        parents = ProcessTree._snapshot()
        found: list[tuple[str, int]] = []
        frontier = [pid]
        while frontier:
            parent = frontier.pop()
            for child, (ppid, name) in parents.items():
                if ppid == parent and child != parent and all(child != p for _, p in found):
                    found.append((name, child))
                    frontier.append(child)
        return found

    @staticmethod
    def _snapshot() -> dict[int, tuple[int, str]]:
        """Map every process id to its parent id and executable name."""

        class Entry(ctypes.Structure):
            _fields_ = (
                ("dwSize", ctypes.c_uint32),
                ("cntUsage", ctypes.c_uint32),
                ("th32ProcessID", ctypes.c_uint32),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", ctypes.c_uint32),
                ("cntThreads", ctypes.c_uint32),
                ("th32ParentProcessID", ctypes.c_uint32),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", ctypes.c_uint32),
                ("szExeFile", ctypes.c_wchar * 260),
            )

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        result: dict[int, tuple[int, str]] = {}
        if not snapshot or snapshot == ctypes.c_void_p(-1).value:
            return result
        try:
            entry = Entry()
            entry.dwSize = ctypes.sizeof(Entry)
            more = kernel32.Process32FirstW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
            while more:
                result[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), entry.szExeFile)
                more = kernel32.Process32NextW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(snapshot))
        return result


@dataclass(slots=True)
class RunWatch:
    """Track phases, their durations, and silence for the heartbeat."""

    clock: Callable[[], float] = time.monotonic
    phase: str = "starting"
    started: float = 0.0
    phase_started: float = 0.0
    last_output: float = 0.0

    def begin(self) -> None:
        """Start the clocks."""
        self.started = self.phase_started = self.last_output = self.clock()

    def saw(self, line: str) -> list[str]:
        """Note an output line; return phase-timing lines when the phase changes."""
        now = self.clock()
        self.last_output = now
        for pattern, phase in PHASES:
            if pattern.search(line) and phase != self.phase:
                note = f"({self.phase} took {self.format(now - self.phase_started)})"
                self.phase, self.phase_started = phase, now
                return [note]
        return []

    def silent_for(self) -> float:
        """Seconds since the last output line or heartbeat."""
        return self.clock() - self.last_output

    def heartbeat(self, processes: Sequence[tuple[str, int]]) -> str:
        """A line saying what is still going on."""
        now = self.clock()
        self.last_output = now
        text = f"… still {self.phase}, {self.format(now - self.phase_started)} in this step"
        text += f", {self.format(now - self.started)} in all"
        if processes:
            text += "; running: " + ", ".join(f"{name} (pid {pid})" for name, pid in processes[:4])
        return text

    def total(self) -> str:
        """The elapsed time since the start."""
        return self.format(self.clock() - self.started)

    @staticmethod
    def format(seconds: float) -> str:
        """``42s`` or ``2m10s`` or ``1h03m``."""
        whole = int(seconds)
        if whole < 60:  # noqa: PLR2004 - one minute
            return f"{whole}s"
        if whole < 3600:  # noqa: PLR2004 - one hour
            return f"{whole // 60}m{whole % 60:02d}s"
        return f"{whole // 3600}h{whole % 3600 // 60:02d}m"


class WingetRunner:
    """PackageRunner adapter: runs one item with ``winget.exe``, unelevated.

    ``executable`` is the argv prefix that stands for ``winget``; tests pass a
    fake. By default it is ``winget`` as found on PATH.
    """

    def __init__(
        self,
        executable: Sequence[str] | None = None,
        *,
        heartbeat: float = HEARTBEAT_SECONDS,
        tick: float = TICK_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        processes: Callable[[int], list[tuple[str, int]]] = ProcessTree.descendants,
    ) -> None:
        self._executable = executable
        self._heartbeat = heartbeat
        self._tick = tick
        self._clock = clock
        self._processes = processes

    def run(
        self, item: PlanItem, progress: ProgressSink, winget_log: str | None = None
    ) -> ItemResult:
        """Run ``item`` to completion, relaying output, and return its result."""
        found = shutil.which("winget")
        if self._executable is not None:
            prefix = list(self._executable)
        else:
            prefix = [found] if found is not None else []
        if not prefix:
            return ItemResult(
                item.seq, ItemStatus.FAILED, message="winget.exe was not found on PATH"
            )
        shown = WingetCommand.run_arguments(item, winget_log)
        args = [*prefix, *shown[1:]]
        progress(Progress(item.seq, ItemStatus.RUNNING, "starting"))
        progress(
            Progress(
                item.seq,
                ItemStatus.RUNNING,
                output="running with: "
                + WingetCommand.join(shown[len(WingetCommand.arguments(item)) :]),
            )
        )
        try:
            process = subprocess.Popen(  # noqa: S603 - validated arguments, no shell
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as err:
            return ItemResult(item.seq, ItemStatus.FAILED, message=f"cannot start winget: {err}")
        recent = self._relay(item, process, progress, winget_log)
        code = process.wait()
        return self.result(item.seq, code, recent, winget_log)

    def _relay(
        self,
        item: PlanItem,
        process: subprocess.Popen[bytes],
        progress: ProgressSink,
        winget_log: str | None,
    ) -> list[str]:
        """Relay output until winget exits; return the last lines for the result."""
        chunks: queue.Queue[bytes | None] = queue.Queue()
        stream = process.stdout
        assert stream is not None  # noqa: S101 - set by stdout=PIPE
        reader = threading.Thread(target=self._read, args=(stream, chunks), daemon=True)
        reader.start()
        console = ConsoleLines(clock=self._clock)
        tail = LogTail(Path(winget_log)) if winget_log is not None else None
        watch = RunWatch(clock=self._clock)
        watch.begin()
        recent: deque[str] = deque(maxlen=OUTPUT_LINES)

        def emit(line: str) -> None:
            recent.append(line)
            progress(Progress(item.seq, ItemStatus.RUNNING, output=line))

        done = False
        while not done:
            try:
                chunk = chunks.get(timeout=self._tick)
            except queue.Empty:
                chunk = b""
            if chunk is None:
                done = True
                lines = console.flush()
            else:
                lines = console.feed(chunk)
            for line in lines:
                for note in watch.saw(line):
                    emit(note)
                    progress(Progress(item.seq, ItemStatus.RUNNING, watch.phase))
                emit(line)
            for line in tail.read() if tail is not None else []:
                emit(line)
            if not done and watch.silent_for() >= self._heartbeat:
                emit(watch.heartbeat(self._processes(process.pid)))
        reader.join(timeout=self._tick)
        emit(f"(winget finished after {watch.total()})")
        return list(recent)

    @staticmethod
    def _read(stream: IO[bytes], chunks: queue.Queue[bytes | None]) -> None:
        """Copy the pipe into the queue until it closes."""
        with contextlib.suppress(OSError, ValueError):
            read = getattr(stream, "read1", stream.read)
            while data := read(CHUNK_BYTES):
                chunks.put(data)
        chunks.put(None)

    @staticmethod
    def result(seq: int, code: int, lines: Sequence[str], winget_log: str | None) -> ItemResult:
        """Map winget's exit code, and the installer's when it printed one, to a result."""
        output = "\n".join(lines)
        reboot = ExitCodes.needs_reboot(code)
        if ExitCodes.is_success(code):
            return ItemResult(
                seq,
                ItemStatus.SUCCEEDED,
                exit_code=code,
                reboot_required=reboot,
                output=output,
                winget_log=winget_log,
            )
        installer = WingetRunner.installer_code(lines)
        message = f"winget exited with {ExitCodes.describe(code)}"
        if installer is not None:
            message += f"; installer exit code {installer}"
        return ItemResult(
            seq,
            ItemStatus.FAILED,
            exit_code=installer if installer is not None else code,
            message=message,
            reboot_required=ExitCodes.unsigned(code) == ExitCodes.REBOOT_FAILED,
            output=output,
            winget_log=winget_log,
        )

    @staticmethod
    def installer_code(lines: Sequence[str]) -> int | None:
        """The installer's own exit code, when winget printed it."""
        for line in reversed(lines):
            if "installer" in line.lower() and (match := INSTALLER_EXIT.search(line)):
                return int(match.group(1))
        return None
