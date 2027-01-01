"""Run user-route items with ``winget.exe`` and relay its output live.

The run is the same command Wingbay shows and copies, plus the flags that keep
it silent and non-interactive. :mod:`wingbay.runs.adapters.relay` turns what winget prints
and logs into progress lines.
"""

from __future__ import annotations

import contextlib
import logging
import queue
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import IO, Final

from wingbay.planning import PlanItem, WingetCommand
from wingbay.runs.adapters.installer_progress import InstallerTail
from wingbay.runs.adapters.process_tree import ProcessTree
from wingbay.runs.adapters.relay import (
    HEARTBEAT_SECONDS,
    STARTING,
    TICK_SECONDS,
    DiagnosticTail,
    ItemRelay,
    RunOutcome,
    WingetLogs,
)
from wingbay.runs.core.models import CancelToken, ItemResult, ItemStatus, Progress, ProgressSink
from wingbay.shared import CommandLine

logger = logging.getLogger(__name__)

CHUNK_BYTES: Final = 4096


class WingetRunner:
    """PackageRunner adapter: runs one item with ``winget.exe``, unelevated.

    ``executable`` is the argv prefix that stands for ``winget``; tests pass a
    fake. By default it is ``winget`` as found on PATH.
    """

    def __init__(  # noqa: PLR0913 - every argument is one injectable part of the run
        self,
        executable: Sequence[str] | None = None,
        *,
        heartbeat: float = HEARTBEAT_SECONDS,
        tick: float = TICK_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        processes: Callable[[int], list[tuple[str, int]]] = ProcessTree.descendants,
        logs: WingetLogs | None = None,
    ) -> None:
        self._executable = executable
        self._heartbeat = heartbeat
        self._tick = tick
        self._clock = clock
        self._processes = processes
        self._logs = logs if logs is not None else WingetLogs.default()

    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,
        installer_log: str | None = None,
        cancel: CancelToken | None = None,
    ) -> ItemResult:
        """Run ``item`` to completion or until interrupted, relaying output.

        Interrupting ends ``winget.exe`` only: an installer it already started
        keeps running, since killing one half way could break the program.
        """
        found = shutil.which("winget")
        if self._executable is not None:
            prefix = list(self._executable)
        else:
            prefix = [found] if found is not None else []
        if not prefix:
            return ItemResult(
                item.seq, ItemStatus.FAILED, message="winget.exe was not found on PATH"
            )
        shown = WingetCommand.run_arguments(item, installer_log)
        args = [*prefix, *shown[1:]]
        progress(Progress(item.seq, ItemStatus.RUNNING, STARTING))
        progress(
            Progress(
                item.seq,
                ItemStatus.RUNNING,
                output="Running with: "
                + CommandLine.join(shown[len(WingetCommand.arguments(item)) :]),
            )
        )
        since = time.time()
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
        relay = ItemRelay(
            item.seq,
            progress,
            tail=DiagnosticTail(self._logs, WingetLogs.marker(item), since),
            installer=InstallerTail(lambda: installer_log, self._clock),
            heartbeat=self._heartbeat,
            clock=self._clock,
            processes=lambda: self._processes(process.pid),
        )
        try:
            recent = self._relay(process, relay, cancel or CancelToken())
        except KeyboardInterrupt:
            process.kill()  # the CLI's second Ctrl+C quits at once; leave no WinGet behind
            raise
        if recent is None:
            return replace(relay.interrupted(), installer_log=installer_log)
        code = process.wait()
        return RunOutcome.result(
            item.seq,
            code,
            recent,
            winget_log=relay.log_path,
            installer_log=installer_log,
        )

    def _relay(
        self, process: subprocess.Popen[bytes], relay: ItemRelay, cancel: CancelToken
    ) -> list[str] | None:
        """Relay output until winget exits; return the last lines, or None when interrupted."""
        chunks: queue.Queue[bytes | None] = queue.Queue()
        stream = process.stdout
        assert stream is not None  # noqa: S101 - set by stdout=PIPE
        reader = threading.Thread(target=self._read, args=(stream, chunks), daemon=True)
        reader.start()
        while True:
            try:
                chunk = chunks.get(timeout=self._tick)
            except queue.Empty:
                chunk = b""
            if chunk is None:
                break
            relay.feed(chunk)
            relay.poll()
            if cancel.is_interrupted and process.poll() is None:
                process.kill()
                process.wait()
                return None
        reader.join(timeout=self._tick)
        process.wait()
        return relay.finish()

    @staticmethod
    def _read(stream: IO[bytes], chunks: queue.Queue[bytes | None]) -> None:
        """Copy the pipe into the queue until it closes."""
        with contextlib.suppress(OSError, ValueError):
            read = getattr(stream, "read1", stream.read)
            while data := read(CHUNK_BYTES):
                chunks.put(data)
        chunks.put(None)
