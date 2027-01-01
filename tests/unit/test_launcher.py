"""Launcher and installation logic over a Win32 double (runs on any OS)."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from typing import cast

import pytest

from tests.support.builders import ADMIN, item, package
from tests.support.fake_win32 import FakeWin32
from wingbay.broker import BrokerInstallation, BrokerLauncher, ElevatedStarter, PlanRules, Win32
from wingbay.broker.adapters import installation as installation_module
from wingbay.broker.adapters.installation import PackagedBroker
from wingbay.broker.adapters.launcher import EXIT_STOPPED, BrokerPipeSession, LaunchSettings
from wingbay.broker.adapters.win32 import StartedProcess
from wingbay.broker.core.errors import ProtocolError
from wingbay.broker.core.protocol import PROTOCOL_VERSION
from wingbay.runs import (
    BrokerError,
    BrokerLostError,
    BrokerState,
    CancelToken,
    ItemStatus,
    Progress,
    WingetLogs,
)

SHA = PackagedBroker.sha256()


class FixedStarter:
    def __init__(self, pid: int = 4242) -> None:
        self.started: list[str] = []
        self.pid = pid

    def start(self, pipe_name: str) -> StartedProcess:
        self.started.append(pipe_name)
        return StartedProcess(77, self.pid)


def launcher(
    win32: FakeWin32,
    starter: FixedStarter | None = None,
    logs: Path | None = None,
    installer_logs: Path | None = None,
) -> BrokerLauncher:
    native = cast(Win32, win32)
    settings = LaunchSettings(
        heartbeat=1e9,
        logs=WingetLogs(logs or Path("no-such-diag-folder")),
        installer_logs=installer_logs or Path("no-such-installer-folder"),
        processes=lambda _pid: [],
    )
    return BrokerLauncher(
        native, BrokerInstallation(native), starter or FixedStarter(), PlanRules(), settings
    )


def hello(sha: str = SHA, protocol: int = PROTOCOL_VERSION) -> dict[str, object]:
    return {"type": "hello", "protocol": protocol, "sha256": sha}


def test_open_creates_a_private_pipe_and_freezes_the_plan() -> None:
    win32 = FakeWin32()
    win32.reply(hello(), {"type": "accepted", "seqs": [1, 2]})
    starter = FixedStarter()

    session = launcher(win32, starter).open([item(1, decision=ADMIN), item(2, decision=ADMIN)])

    name, sddl = win32.pipes[0]
    assert name == starter.started[0]
    assert name.startswith("wingbay-")
    assert len(name) == len("wingbay-") + 32
    assert sddl == "D:P(A;;GA;;;S-1-5-21-1-2-3-1001)(A;;GA;;;SY)"
    assert win32.written[0]["type"] == "plan"
    assert (session.accepts(1), session.accepts(2), session.accepts(3)) == (True, True, False)


def test_names_are_unique_per_launch() -> None:
    win32 = FakeWin32()
    for _ in range(2):
        win32.reply(hello(), {"type": "accepted", "seqs": [1]})
        launcher(win32).open([item(1, decision=ADMIN)])

    assert win32.pipes[0][0] != win32.pipes[1][0]


def test_nothing_eligible_starts_nothing() -> None:
    win32 = FakeWin32()
    starter = FixedStarter()

    session = launcher(win32, starter).open([item(1, pkg=package(source="msstore"))])

    assert (starter.started, win32.pipes, session.accepts(1)) == ([], [], False)
    session.close()


@pytest.mark.parametrize(
    ("replies", "message"),
    [
        ([{"type": "accepted", "seqs": [1]}], "Expected hello"),
        ([hello(protocol=1)], "protocol 1"),
        ([hello(sha="0" * 64)], "hash does not match"),
        ([hello(), {"type": "rejected", "reason": "source not allowed"}], "source not allowed"),
        ([hello(), {"type": "error", "reason": "policy enabled"}], "policy enabled"),
        ([hello(), {"type": "progress", "seq": 1, "status": "running"}], "unexpected reply"),
        ([hello()], "closed the pipe"),
    ],
)
def test_untrusted_or_refusing_brokers_raise_and_release_handles(
    replies: list[dict[str, object]], message: str
) -> None:
    win32 = FakeWin32()
    win32.reply(*replies)

    with pytest.raises(BrokerError, match=message):
        launcher(win32).open([item(1, decision=ADMIN)])
    assert set(win32.closed) == {11, 77}


def test_a_different_client_process_is_refused() -> None:
    win32 = FakeWin32()
    win32.client = 5000

    with pytest.raises(BrokerError, match="other than the launched broker"):
        launcher(win32).open([item(1, decision=ADMIN)])


def test_connect_failure_closes_the_pipe() -> None:
    win32 = FakeWin32()
    win32.connect_error = BrokerError("The broker exited before connecting")

    with pytest.raises(BrokerError, match="exited"):
        launcher(win32).open([item(1, decision=ADMIN)])
    assert 11 in win32.closed


def open_session(
    win32: FakeWin32,
    seqs: list[int],
    logs: Path | None = None,
    installer_logs: Path | None = None,
) -> BrokerPipeSession:
    win32.reply(hello(), {"type": "accepted", "seqs": seqs})
    opened = launcher(win32, logs=logs, installer_logs=installer_logs)
    return opened.open([item(s, decision=ADMIN) for s in seqs])


def chunk(text: bytes) -> dict[str, object]:
    return {"type": "output", "seq": 1, "data": base64.b64encode(text).decode()}


def test_run_relays_the_broker_output_and_the_outcome(tmp_path: Path) -> None:
    win32 = FakeWin32()
    session = open_session(win32, [1], logs=tmp_path)
    log = tmp_path / "WinGet-1.log"
    log.write_text(
        "2026-01-01 00:00:00.000 <I> [CORE] Command line Args: winget.exe upgrade --exact "
        "--id Contoso.Item1 --silent\n2026-01-01 00:00:00.001 <W> [CORE] slow mirror\n",
        encoding="utf-8",
    )
    win32.reply(
        {"type": "progress", "seq": 1, "status": "running"},
        chunk(b"Found Contoso Widget\r\nDownloading https://example.invalid/w.zip\r\n"),
        chunk(b"Successfully installed\x1b[0m\r\n"),
        {"type": "result", "seq": 1, "exitCode": 0, "hresult": 0, "rebootRequired": False},
        chunked=True,
    )
    seen: list[Progress] = []

    result = session.run(1, seen.append)

    output = [event.output for event in seen if event.output]
    assert result.status is ItemStatus.SUCCEEDED
    assert output[0] == "Running as administrator through the broker"
    assert "Found Contoso Widget" in output
    assert "Successfully installed" in output
    assert "WinGet warning: slow mirror" in output
    assert output[-1].startswith("WinGet finished in ")
    assert "Downloading" in [event.detail for event in seen]
    assert result.winget_log == str(log)
    assert "Successfully installed" in result.output
    assert win32.written[-1] == {"type": "run", "seq": 1}
    assert not session.accepts(1)


def test_run_shows_the_step_an_elevated_installer_logs(tmp_path: Path) -> None:
    win32 = FakeWin32()
    session = open_session(win32, [1], installer_logs=tmp_path)
    log = tmp_path / "Contoso.Item1.2.0.0-26-01-01-10-00-00.log"
    log.write_text("Action start 10:00:01: InstallFiles.\r\n", encoding="utf-16", newline="")
    win32.reply(
        chunk(b"Starting package install...\r\n"),
        {"type": "progress", "seq": 1, "status": "running"},
        {"type": "result", "seq": 1, "exitCode": 0, "hresult": 0, "rebootRequired": False},
        chunked=True,
    )
    seen: list[Progress] = []

    result = session.run(1, seen.append)

    assert "Installer copying files" in [event.detail for event in seen]
    assert result.installer_log == str(log)


def test_run_output_for_another_seq_is_a_protocol_error() -> None:
    win32 = FakeWin32()
    session = open_session(win32, [1, 2])
    win32.reply({"type": "output", "seq": 2, "data": "aGk="})

    with pytest.raises(ProtocolError):
        session.run(1, lambda _: None)


def test_run_outside_the_plan_is_refused_locally() -> None:
    session = open_session(FakeWin32(), [1])

    with pytest.raises(BrokerError, match="frozen plan"):
        session.run(2, lambda _: None)


def test_broker_error_mid_run_raises() -> None:
    win32 = FakeWin32()
    session = open_session(win32, [1])
    win32.reply({"type": "error", "reason": "parent exited"})

    with pytest.raises(BrokerError, match="parent exited"):
        session.run(1, lambda _: None)


def test_a_broker_that_stopped_before_the_item_reports_it_had_not_started() -> None:
    win32 = FakeWin32()
    session = open_session(win32, [1])
    win32.reply({"type": "error", "reason": "idle timeout"})

    with pytest.raises(BrokerLostError, match="idle timeout") as raised:
        session.run(1, lambda _: None)

    assert not raised.value.started


def test_a_closed_pipe_before_the_item_reports_it_had_not_started() -> None:
    session = open_session(FakeWin32(), [1])

    with pytest.raises(BrokerLostError, match="closed the pipe") as raised:
        session.run(1, lambda _: None)

    assert not raised.value.started


def test_a_failed_run_request_reports_it_had_not_started() -> None:
    win32 = FakeWin32()
    session = open_session(win32, [1])

    def broken(_pipe: int, _data: bytes, _timeout_ms: int) -> None:
        msg = "The pipe is being closed"
        raise BrokerError(msg)

    win32.write = broken  # ty: ignore[invalid-assignment]

    with pytest.raises(BrokerLostError) as raised:
        session.run(1, lambda _: None)

    assert not raised.value.started


def test_a_broker_lost_after_the_item_started_says_so() -> None:
    win32 = FakeWin32()
    session = open_session(win32, [1])
    win32.reply({"type": "progress", "seq": 1, "status": "running"})

    with pytest.raises(BrokerLostError, match="closed the pipe") as raised:
        session.run(1, lambda _: None)

    assert raised.value.started


def test_unexpected_message_mid_run_is_a_protocol_error() -> None:
    win32 = FakeWin32()
    session = open_session(win32, [1, 2])
    win32.reply({"type": "progress", "seq": 2, "status": "running"})

    with pytest.raises(ProtocolError):
        session.run(1, lambda _: None)


def test_close_releases_everything_once() -> None:
    win32 = FakeWin32()
    session = open_session(win32, [1])
    win32.exit_code = None

    session.close()
    session.close()

    assert win32.closed == [11, 77]
    assert not session.accepts(1)


@pytest.mark.parametrize(
    ("outcome", "status", "reboot"),
    [
        ({"exitCode": 0, "rebootRequired": False}, ItemStatus.SUCCEEDED, False),
        ({"exitCode": 0, "rebootRequired": True}, ItemStatus.SUCCEEDED, True),
        ({"exitCode": -1978334967, "rebootRequired": False}, ItemStatus.SUCCEEDED, True),
        ({"exitCode": -1978334966, "rebootRequired": False}, ItemStatus.FAILED, True),
        ({"exitCode": 1603, "rebootRequired": False}, ItemStatus.FAILED, False),
    ],
)
def test_outcome_mapping(outcome: dict[str, object], status: ItemStatus, reboot: bool) -> None:
    win32 = FakeWin32()
    session = open_session(win32, [1])
    win32.reply({"type": "result", "seq": 1, "hresult": 0, **outcome})

    result = session.run(1, lambda _: None)

    assert (result.status, result.reboot_required) == (status, reboot)


def test_elevated_starter_uses_the_known_folder_powershell() -> None:
    win32 = FakeWin32()
    native = cast(Win32, win32)

    ElevatedStarter(native, BrokerInstallation(native)).start("wingbay-" + "a" * 32)

    file, parameters = win32.runas[0]
    assert Path(file) == Path("X:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")
    assert '-File "' + str(Path("X:/Program Files/Wingbay/broker.ps1")) + '"' in parameters
    assert "-Pipe wingbay-" + "a" * 32 in parameters


def test_state_reports_missing_mismatched_and_ready(tmp_path: Path) -> None:
    win32 = FakeWin32(root=str(tmp_path) + "/")
    native = cast(Win32, win32)
    installed = BrokerInstallation(native)
    if installed.state() is BrokerState.UNSUPPORTED:
        pytest.skip("the broker is Windows-only")
    assert installed.state() is BrokerState.NOT_INSTALLED

    installed.script_path.parent.mkdir(parents=True)
    installed.script_path.write_bytes(b"tampered")
    assert installed.state() is BrokerState.HASH_MISMATCH

    installed.script_path.write_bytes(PackagedBroker.script().read_bytes())
    assert installed.state() is BrokerState.READY


def test_packaged_hash_is_the_script_hash() -> None:
    assert hashlib.sha256(PackagedBroker.script().read_bytes()).hexdigest() == SHA


def test_install_runs_a_readable_setup_command_and_verifies_the_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win32 = FakeWin32()
    native = cast(Win32, win32)
    states = iter([BrokerState.READY])
    monkeypatch.setattr(BrokerInstallation, "state", lambda _self: next(states))

    BrokerInstallation(native).install()

    file, parameters = win32.runas[0]
    assert Path(file).name == "powershell.exe"
    assert parameters.startswith('-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "')
    assert "EncodedCommand" not in parameters
    assert 'install-broker.ps1" -Action Install -Source "' in parameters
    assert 'broker.ps1" -Sha256 ' + SHA in parameters
    assert 99 in win32.closed


def test_install_refuses_when_the_result_is_not_trusted(monkeypatch: pytest.MonkeyPatch) -> None:
    win32 = FakeWin32()
    monkeypatch.setattr(BrokerInstallation, "state", lambda _self: BrokerState.HASH_MISMATCH)

    with pytest.raises(BrokerError, match="hash does not match"):
        BrokerInstallation(cast(Win32, win32)).install()


@pytest.mark.parametrize(
    ("code", "message"),
    [(2, "hash does not match"), (3, "missing"), (1, "exit code 1"), (None, "exit code None")],
)
def test_failed_elevated_steps_raise(code: int | None, message: str) -> None:
    win32 = FakeWin32()
    win32.exit_code = code

    with pytest.raises(BrokerError, match=message):
        BrokerInstallation(cast(Win32, win32)).uninstall()


def test_uninstall_names_only_the_action() -> None:
    win32 = FakeWin32()

    BrokerInstallation(cast(Win32, win32)).uninstall()

    parameters = win32.runas[0][1]
    assert parameters.endswith('install-broker.ps1" -Action Uninstall')
    assert "ProgramData" not in parameters


def test_paths_are_double_quoted_and_quotes_are_refused() -> None:
    assert BrokerInstallation.quote(Path("C:/it's here")) == '"' + str(Path("C:/it's here")) + '"'
    with pytest.raises(BrokerError, match="quote"):
        BrokerInstallation.quote(Path('C:/odd"name'))


def test_the_setup_script_ships_with_the_broker() -> None:
    assert PackagedBroker.setup().is_file()


def test_audit_log_location() -> None:
    path = BrokerInstallation(cast("Win32", FakeWin32())).audit_log

    assert path == Path("X:/ProgramData/Wingbay/audit.log")


def test_install_timeout_is_generous() -> None:
    assert installation_module.INSTALL_TIMEOUT_MS >= 60_000


def test_interrupting_closes_the_pipe_so_the_broker_ends_winget(tmp_path: Path) -> None:
    win32 = FakeWin32()
    win32.exit_code = EXIT_STOPPED
    session = open_session(win32, [1, 2], logs=tmp_path)
    cancel = CancelToken()
    cancel.interrupt()
    win32.reply({"type": "progress", "seq": 1, "status": "running"})
    seen: list[Progress] = []

    result = session.run(1, seen.append, cancel)

    assert win32.closed == [11, 77], "the pipe closes first, then the process handle"
    assert result.status is ItemStatus.FAILED
    assert result.message == "interrupted; the installer had not started"
    assert seen[-1].output.startswith("WinGet stopped after")
    assert not session.accepts(2)


def test_an_installer_that_started_before_the_interrupt_may_finish(tmp_path: Path) -> None:
    win32 = FakeWin32()
    win32.exit_code = EXIT_STOPPED
    session = open_session(win32, [1], logs=tmp_path)
    cancel = CancelToken()
    win32.reply(
        chunk(b"Starting package install...\r\n"),
        {"type": "progress", "seq": 1, "status": "running"},
    )

    def interrupt(event: Progress) -> None:
        if event.output.startswith("Starting package install"):
            cancel.interrupt()

    result = session.run(1, interrupt, cancel)

    assert result.message == "interrupted; the installer had already started and may still finish"


@pytest.mark.parametrize("exit_code", [None, 0, 4])
def test_a_broker_that_did_not_end_winget_says_it_may_still_finish(
    tmp_path: Path, exit_code: int | None
) -> None:
    win32 = FakeWin32()
    win32.exit_code = exit_code
    session = open_session(win32, [1], logs=tmp_path)
    cancel = CancelToken()
    cancel.interrupt()
    win32.reply({"type": "progress", "seq": 1, "status": "running"})

    seen: list[Progress] = []

    result = session.run(1, seen.append, cancel)

    assert result.status is ItemStatus.FAILED
    assert result.message.startswith("interrupted; WinGet runs as administrator")
    assert seen[-1].output.startswith("Stopped waiting for WinGet after")


def test_the_stopped_exit_code_matches_the_broker() -> None:
    script = PackagedBroker.script().read_text(encoding="utf-8")

    assert f"[int]$ExitStopped = {EXIT_STOPPED}\n" in script
