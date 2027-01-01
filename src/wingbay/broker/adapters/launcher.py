"""Start the elevated broker for one run and talk to it over a private pipe."""

from __future__ import annotations

import logging
import os
import secrets
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final, Protocol

from wingbay.broker.adapters.installation import BrokerInstallation
from wingbay.broker.adapters.win32 import StartedProcess, Win32
from wingbay.broker.core.errors import ProtocolError
from wingbay.broker.core.protocol import (
    MAX_LINE_BYTES,
    PROTOCOL_VERSION,
    Accepted,
    BrokerMessage,
    Failure,
    Hello,
    MessageParser,
    Outcome,
    OutputChunk,
    PlanEntry,
    PlanRules,
    ProgressNote,
    Rejected,
)
from wingbay.planning import PlanItem
from wingbay.runs import (
    HEARTBEAT_SECONDS,
    BrokerError,
    BrokerLostError,
    BrokerState,
    CancelToken,
    DiagnosticTail,
    InstallerLog,
    InstallerTail,
    ItemRelay,
    ItemResult,
    ItemStatus,
    ProcessTree,
    Progress,
    ProgressSink,
    RunOutcome,
    WingetLogs,
)

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_MS: Final = 120_000  # includes the time the user takes on the UAC prompt
REPLY_TIMEOUT_MS: Final = 90_000  # plan validation runs two short winget queries
WRITE_TIMEOUT_MS: Final = 10_000
EXIT_WAIT_MS: Final = 5_000
NO_TIMEOUT: Final = 0xFFFFFFFF
LEFT_RUNNING: Final = "interrupted; WinGet runs as administrator and may still finish"
# broker.ps1's exit code after it ended winget because the pipe closed.
EXIT_STOPPED: Final = 5


class BrokerStarter(Protocol):
    """Start a broker process that will dial ``pipe_name``."""

    def start(self, pipe_name: str) -> StartedProcess:
        """Start the broker and return its process handle and id."""


class ElevatedStarter:
    """Start the installed broker with ShellExecuteEx ``runas`` (one UAC prompt)."""

    def __init__(self, win32: Win32, installation: BrokerInstallation) -> None:
        self._win32 = win32
        self._installation = installation

    def start(self, pipe_name: str) -> StartedProcess:
        """Run the in-box Windows PowerShell on the protected broker script."""
        parameters = (
            "-NoProfile -NonInteractive -ExecutionPolicy Bypass "
            f'-File "{self._installation.script_path}" '
            f"-Pipe {pipe_name} -ParentPid {os.getpid()}"
        )
        return self._win32.shell_execute_runas(str(self._installation.powershell_path), parameters)


@dataclass(frozen=True, slots=True)
class LaunchSettings:
    """Timeouts for one broker launch, and how its output is followed."""

    connect_ms: int = CONNECT_TIMEOUT_MS
    reply_ms: int = REPLY_TIMEOUT_MS
    heartbeat: float = HEARTBEAT_SECONDS
    logs: WingetLogs | None = None
    # Where WinGet has installers write their logs; its default folder when None.
    installer_logs: Path | None = None
    processes: Callable[[int], list[tuple[str, int]]] = ProcessTree.descendants


class BrokerLauncher:
    """BrokerGateway adapter: one elevated broker per run, admin items only."""

    def __init__(
        self,
        win32: Win32,
        installation: BrokerInstallation,
        starter: BrokerStarter,
        rules: PlanRules,
        settings: LaunchSettings | None = None,
    ) -> None:
        self._win32 = win32
        self._installation = installation
        self._starter = starter
        self._rules = rules
        self._settings = settings or LaunchSettings()

    def state(self) -> BrokerState:
        """Return whether the installed broker is present and trusted."""
        return self._installation.state()

    def can_run(self, item: PlanItem) -> bool:
        """True when the plan rules produce a broker entry for ``item``."""
        return self._rules.entry_for(item) is not None

    def open(self, items: Sequence[PlanItem]) -> BrokerPipeSession:
        """Create the pipe, start the broker, verify it, and freeze the plan."""
        entries = [entry for item in items if (entry := self._rules.entry_for(item))]
        if not entries:
            return BrokerPipeSession.empty()
        name = f"wingbay-{secrets.token_hex(16)}"
        sddl = f"D:P(A;;GA;;;{self._win32.current_user_sid()})(A;;GA;;;SY)"
        pipe = self._win32.create_pipe(name, sddl)
        process: StartedProcess | None = None
        try:
            process = self._starter.start(name)
            channel = PipeChannel(self._win32, pipe, process.handle)
            self._win32.connect_pipe(pipe, process.handle, self._settings.connect_ms)
            self._verify_client(pipe, process)
            self._handshake(channel)
            accepted = self._freeze(channel, entries)
        except BaseException:
            self._win32.close(pipe)
            if process is not None:
                self._win32.close(process.handle)
            raise
        return BrokerPipeSession(
            self._win32,
            channel,
            process,
            {entry.seq: entry for entry in entries if entry.seq in accepted},
            self._settings,
        )

    # Internals

    def _verify_client(self, pipe: int, process: StartedProcess) -> None:
        """Require that the process on the other end is the one we started."""
        if self._win32.client_pid(pipe) != process.pid:
            msg = "A process other than the launched broker connected to the pipe"
            raise BrokerError(msg)

    def _handshake(self, channel: PipeChannel) -> None:
        """Require the expected protocol version and broker hash."""
        hello = channel.receive(self._settings.reply_ms)
        if not isinstance(hello, Hello):
            msg = f"Expected hello from the broker, got {type(hello).__name__}"
            raise BrokerError(msg)
        if hello.protocol != PROTOCOL_VERSION:
            msg = f"Broker speaks protocol {hello.protocol}, expected {PROTOCOL_VERSION}"
            raise BrokerError(msg)
        if hello.sha256 != self._installation.expected_sha256:
            msg = "Broker script hash does not match this version of Wingbay"
            raise BrokerError(msg)

    def _freeze(self, channel: PipeChannel, entries: Sequence[PlanEntry]) -> frozenset[int]:
        """Send the plan and return the seqs the broker froze."""
        channel.send(MessageParser.plan_message(entries))
        reply = channel.receive(self._settings.reply_ms)
        if isinstance(reply, Accepted):
            return frozenset(reply.seqs)
        reason = reply.reason if isinstance(reply, Rejected | Failure) else "unexpected reply"
        msg = f"Broker refused the plan: {reason}"
        raise BrokerError(msg)


class PipeChannel:
    """Line framing over an overlapped pipe handle."""

    def __init__(self, win32: Win32, pipe: int, process: int) -> None:
        self._win32 = win32
        self._pipe = pipe
        self._process = process
        self._buffer = b""

    @property
    def pipe(self) -> int:
        """The pipe handle."""
        return self._pipe

    def send(self, data: bytes) -> None:
        """Write one framed message."""
        self._win32.write(self._pipe, data, WRITE_TIMEOUT_MS)

    def receive(self, timeout_ms: int) -> BrokerMessage:
        """Read and parse one message.

        Raises:
            BrokerError: If the pipe closes, times out, or the message is malformed.
        """
        while b"\n" not in self._buffer:
            if len(self._buffer) > MAX_LINE_BYTES:
                msg = "Broker message exceeds the line limit"
                raise ProtocolError(msg)
            chunk = self._win32.read(self._pipe, self._process, timeout_ms)
            if not chunk:
                msg = "The broker closed the pipe"
                raise BrokerError(msg)
            self._buffer += chunk
        line, _, self._buffer = self._buffer.partition(b"\n")
        return MessageParser.decode(line.rstrip(b"\r"))


class BrokerPipeSession:
    """BrokerSession over the pipe: run frozen seqs, each once, relaying their output."""

    def __init__(
        self,
        win32: Win32 | None,
        channel: PipeChannel | None,
        process: StartedProcess | None,
        entries: dict[int, PlanEntry],
        settings: LaunchSettings | None = None,
    ) -> None:
        self._win32 = win32
        self._channel = channel
        self._process = process
        self._entries = entries
        self._settings = settings or LaunchSettings()
        self._logs = self._settings.logs or WingetLogs.default()
        self._done: set[int] = set()
        self._closed = False
        # The broker's exit code once closed; None while it runs or did not exit in time.
        self._exit_code: int | None = None

    @classmethod
    def empty(cls) -> BrokerPipeSession:
        """A session that accepts nothing, so no broker is started."""
        return cls(None, None, None, {})

    def accepts(self, seq: int) -> bool:
        """True when the broker froze ``seq`` and it has not run yet."""
        return seq in self._entries and seq not in self._done and not self._closed

    def run(
        self, seq: int, progress: ProgressSink, cancel: CancelToken | None = None
    ) -> ItemResult:
        """Ask the broker to run ``seq``, relay its output, and wait for its result.

        The broker sends something at least every half second. Once interrupted,
        the next message ends the wait: this process cannot end an elevated
        WinGet, so it closes the pipe and the broker ends it (ADR-0036).
        """
        if self._channel is None or not self.accepts(seq):
            msg = f"Seq {seq} is not in the broker's frozen plan"
            raise BrokerError(msg)
        self._done.add(seq)
        entry = self._entries[seq]
        progress(Progress(seq, ItemStatus.RUNNING, "Running as administrator"))
        progress(
            Progress(seq, ItemStatus.RUNNING, output="Running as administrator through the broker")
        )
        began = time.time()

        def installer_log() -> str | None:
            return InstallerLog.find(entry.id, began, self._settings.installer_logs)

        relay = ItemRelay(
            seq,
            progress,
            tail=DiagnosticTail(self._logs, WingetLogs.marker_for(entry.op, entry.id), began),
            installer=InstallerTail(installer_log),
            heartbeat=self._settings.heartbeat,
            processes=self._broker_processes,
        )
        try:
            self._channel.send(MessageParser.run_message(seq))
        except BrokerError as err:
            raise BrokerLostError(str(err), started=False) from err
        started = False
        while True:
            message = self._receive(started=started)
            started = started or self._about(message, seq)
            if cancel is not None and cancel.is_interrupted and not isinstance(message, Outcome):
                return self._interrupted(relay)
            match message:
                case OutputChunk(seq=got, data=data) if got == seq:
                    relay.feed(data)
                    relay.poll()
                case ProgressNote(seq=got) if got == seq:
                    relay.poll()
                case Outcome(seq=got) if got == seq:
                    lines = relay.finish()
                    return RunOutcome.result(
                        seq,
                        message.exit_code,
                        lines,
                        winget_log=relay.log_path,
                        installer_log=installer_log(),
                        reboot=message.reboot_required,
                    )
                case Failure(reason=reason):
                    # The broker refuses or exits only between messages; before its first
                    # message for this seq, the item had not started.
                    msg = f"Broker error: {reason}"
                    raise BrokerLostError(msg, started=started)
                case _:
                    msg = f"Unexpected broker message while running seq {seq}"
                    raise ProtocolError(msg)

    def _interrupted(self, relay: ItemRelay) -> ItemResult:
        """Close the pipe, so the broker ends its winget, and say whether it did."""
        self.close()
        if self._exit_code == EXIT_STOPPED:
            return relay.interrupted()
        return replace(relay.interrupted(ended=False), message=LEFT_RUNNING)

    def _receive(self, *, started: bool) -> BrokerMessage:
        """The next message; a closed pipe means the broker is lost."""
        if self._channel is None:
            msg = "The broker is not running"
            raise BrokerLostError(msg, started=started)
        try:
            return self._channel.receive(NO_TIMEOUT)
        except ProtocolError:
            raise
        except BrokerError as err:
            raise BrokerLostError(str(err), started=started) from err

    @staticmethod
    def _about(message: BrokerMessage, seq: int) -> bool:
        """True when the broker said something about ``seq``: it has started it."""
        return isinstance(message, (OutputChunk, ProgressNote, Outcome)) and message.seq == seq

    def close(self) -> None:
        """Close the pipe so the broker ends its winget and exits, then release its handle."""
        if self._closed:
            return
        self._closed = True
        if self._win32 is None or self._channel is None or self._process is None:
            return
        self._win32.close(self._channel.pipe)
        self._exit_code = self._win32.wait_process(self._process.handle, EXIT_WAIT_MS)
        if self._exit_code is None:
            logger.warning("Broker did not exit within %d ms", EXIT_WAIT_MS)
        self._win32.close(self._process.handle)

    def _broker_processes(self) -> list[tuple[str, int]]:
        """What the broker is running now, for the heartbeat."""
        if self._process is None:
            return []
        return self._settings.processes(self._process.pid)
