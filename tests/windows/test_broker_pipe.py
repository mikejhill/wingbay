"""End-to-end launcher and broker tests over a real pipe, without elevation.

The broker runs through tests/harness/broker-harness.ps1 in dry-run mode, so
no package is installed, upgraded, or removed. Plan validation runs two
read-only winget queries (settings export and source export).
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import override

import pytest

from wingbay.broker import BrokerInstallation, BrokerLauncher, PlanRules, Win32
from wingbay.broker.adapters.installation import PackagedBroker
from wingbay.broker.adapters.launcher import EXIT_STOPPED, LaunchSettings
from wingbay.broker.adapters.win32 import StartedProcess
from wingbay.broker.core.protocol import Failure, MessageParser
from wingbay.packages import Action, Package
from wingbay.planning import PlanItem, Route
from wingbay.planning.models import RouteDecision, RouteReason
from wingbay.runs import BrokerError, CancelToken, ItemStatus, Progress

pytestmark = [
    pytest.mark.windows,
    pytest.mark.security,
    pytest.mark.skipif(sys.platform != "win32", reason="named pipes need Windows"),
]

ROOT = Path(__file__).resolve().parents[2]
BROKER = ROOT / "src" / "wingbay" / "resources" / "broker.ps1"
HARNESS = ROOT / "tests" / "harness" / "broker-harness.ps1"
SETTINGS = LaunchSettings(connect_ms=30_000, reply_ms=60_000)
ADMIN = RouteDecision(Route.ADMIN, RouteReason.ELEVATION_REQUIRED)


class HarnessStarter:
    """Start the broker harness as an ordinary child process."""

    def __init__(
        self, win32: Win32, *, claimed_parent: int | None = None, waiting: bool = False
    ) -> None:
        self._win32 = win32
        self._waiting = waiting
        self._claimed_parent = claimed_parent
        self.processes: list[subprocess.Popen[bytes]] = []

    def start(self, pipe_name: str) -> StartedProcess:
        """Launch the harness and open a handle to it."""
        installation = BrokerInstallation(self._win32)
        process = subprocess.Popen(  # noqa: S603 - fixed in-box executable and test script
            [
                str(installation.powershell_path),
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(HARNESS),
                "-BrokerPath",
                str(BROKER),
                "-PipeName",
                pipe_name,
                "-ServerPid",
                str(self._claimed_parent or os.getpid()),
                *(["-Waiting"] if self._waiting else []),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        self.processes.append(process)
        return StartedProcess(self._win32.open_process(process.pid), process.pid)


class ImpostorStarter(HarnessStarter):
    """Report a different pid than the process that dials the pipe."""

    @override
    def start(self, pipe_name: str) -> StartedProcess:
        """Launch the harness but claim another process launched."""
        started = super().start(pipe_name)
        return StartedProcess(started.handle, started.pid + 4)


class PinnedInstallation(BrokerInstallation):
    """An installation whose expected hash the test chooses."""

    def __init__(self, win32: Win32, sha256: str) -> None:
        super().__init__(win32)
        self._sha256 = sha256

    @property
    @override
    def expected_sha256(self) -> str:
        """The hash the launcher requires in the broker hello."""
        return self._sha256


@pytest.fixture
def win32() -> Win32:
    """Real Win32 wrappers."""
    return Win32()


@pytest.fixture
def starter(win32: Win32) -> Iterator[HarnessStarter]:
    """A harness starter that reaps its children."""
    started = HarnessStarter(win32)
    yield started
    for process in started.processes:
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()


def admin_item(seq: int, package_id: str = "Contoso.Widget", source: str = "winget") -> PlanItem:
    """A synthetic admin upgrade item."""
    package = Package(package_id, "Widget", "1.0.0", "2.0.0", source)
    return PlanItem(seq, Action.UPGRADE, package, ADMIN, target_version="2.0.0")


def launcher_for(
    win32: Win32,
    starter: HarnessStarter,
    *,
    sha256: str | None = None,
    sources: tuple[str, ...] = ("winget",),
) -> BrokerLauncher:
    """A launcher wired to the harness."""
    installation = PinnedInstallation(win32, sha256 or PackagedBroker.sha256())
    return BrokerLauncher(win32, installation, starter, PlanRules(sources), SETTINGS)


def test_packaged_hash_matches_broker_script() -> None:
    actual = hashlib.sha256(BROKER.read_bytes()).hexdigest()

    assert PackagedBroker.sha256() == actual, (
        "run 'uv run poe broker-hash' after editing broker.ps1"
    )


def test_dry_run_item_succeeds_through_the_broker(win32: Win32, starter: HarnessStarter) -> None:
    launcher = launcher_for(win32, starter)
    seen: list[Progress] = []

    session = launcher.open([admin_item(1), admin_item(2, "Contoso.Gadget")])
    try:
        accepted = [session.accepts(1), session.accepts(2), session.accepts(3)]
        first = session.run(1, seen.append)
        second = session.run(2, seen.append)
    finally:
        session.close()

    assert accepted == [True, True, False]
    assert (first.status, first.exit_code) == (ItemStatus.SUCCEEDED, 0)
    assert second.status is ItemStatus.SUCCEEDED
    starts = [p.seq for p in seen if p.detail == "Running as administrator"]
    assert starts == [1, 2], f"expected one start per item, got {seen}"
    assert {p.seq for p in seen} == {1, 2}


def test_seq_runs_at_most_once(win32: Win32, starter: HarnessStarter) -> None:
    session = launcher_for(win32, starter).open([admin_item(1), admin_item(2, "Contoso.Gadget")])
    try:
        session.run(1, lambda _: None)

        with pytest.raises(BrokerError, match="frozen plan"):
            session.run(1, lambda _: None)
    finally:
        session.close()


def test_interrupting_makes_the_broker_end_its_command(win32: Win32) -> None:
    waiting = HarnessStarter(win32, waiting=True)
    session = launcher_for(win32, waiting).open([admin_item(1), admin_item(2, "Contoso.Gadget")])
    cancel = CancelToken()
    stop = threading.Timer(1.5, cancel.interrupt)
    stop.start()
    try:
        result = session.run(1, lambda _: None, cancel)
    finally:
        stop.cancel()
        session.close()

    process = waiting.processes[0]
    code = process.wait(timeout=30)
    assert code == EXIT_STOPPED, process.stderr.read() if process.stderr else ""
    assert result.status is ItemStatus.FAILED
    assert result.message == "interrupted; the installer had not started"


def test_hash_mismatch_refuses_the_broker(win32: Win32, starter: HarnessStarter) -> None:
    launcher = launcher_for(win32, starter, sha256="0" * 64)

    with pytest.raises(BrokerError, match="hash does not match"):
        launcher.open([admin_item(1)])


def test_unexpected_client_pid_is_refused(win32: Win32) -> None:
    impostor = ImpostorStarter(win32)
    launcher = launcher_for(win32, impostor)

    with pytest.raises(BrokerError, match="other than the launched broker"):
        launcher.open([admin_item(1)])
    for process in impostor.processes:
        process.wait(timeout=30)


def test_broker_refuses_a_server_that_is_not_its_parent(win32: Win32) -> None:
    wrong_parent = HarnessStarter(win32, claimed_parent=os.getppid())
    launcher = launcher_for(win32, wrong_parent)

    with pytest.raises(BrokerError):
        launcher.open([admin_item(1)])
    process = wrong_parent.processes[0]
    assert process.wait(timeout=30) == 3, process.stderr.read() if process.stderr else ""


def test_broker_rejects_sources_outside_its_allowlist(
    win32: Win32, starter: HarnessStarter
) -> None:
    launcher = launcher_for(win32, starter, sources=("winget", "contoso-feed"))

    with pytest.raises(BrokerError, match="refused the plan"):
        launcher.open([admin_item(1, source="contoso-feed")])


def test_broker_refuses_a_run_outside_the_frozen_plan(
    win32: Win32, starter: HarnessStarter
) -> None:
    session = launcher_for(win32, starter).open([admin_item(1)])
    channel = session._channel
    assert channel is not None
    try:
        channel.send(MessageParser.run_message(7))
        reply = channel.receive(30_000)
    finally:
        session.close()
    assert isinstance(reply, Failure), f"expected an error message, got {reply}"
    assert starter.processes[0].wait(timeout=30) == 3


def test_second_pipe_instance_with_the_same_name_is_refused(win32: Win32) -> None:
    name = "wingbay-" + "ab" * 16
    sddl = f"D:P(A;;GA;;;{win32.current_user_sid()})(A;;GA;;;SY)"
    first = win32.create_pipe(name, sddl)
    try:
        with pytest.raises(BrokerError):
            win32.create_pipe(name, sddl)
    finally:
        win32.close(first)


def test_items_from_other_sources_never_start_a_broker(
    win32: Win32, starter: HarnessStarter
) -> None:
    session = launcher_for(win32, starter).open([admin_item(1, source="msstore")])

    assert not session.accepts(1)
    assert starter.processes == [], "no broker should start when nothing is eligible"
    session.close()
