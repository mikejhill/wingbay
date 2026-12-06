"""Launcher and installation logic over a Win32 double (runs on any OS)."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from typing import cast

import pytest

from tests.support.builders import ADMIN, item, package
from tests.support.fake_win32 import FakeWin32
from wingbay.core.ports import BrokerState
from wingbay.elevation import installation as installation_module
from wingbay.elevation.installation import BrokerInstallation, PackagedBroker
from wingbay.elevation.launcher import (
    BrokerLauncher,
    BrokerPipeSession,
    ElevatedStarter,
)
from wingbay.elevation.protocol import PROTOCOL_VERSION, Outcome, PlanRules
from wingbay.elevation.win32 import StartedProcess, Win32
from wingbay.exceptions import BrokerError, ProtocolError
from wingbay.models import ItemStatus

SHA = PackagedBroker.sha256()


class FixedStarter:
    def __init__(self, pid: int = 4242) -> None:
        self.started: list[str] = []
        self.pid = pid

    def start(self, pipe_name: str) -> StartedProcess:
        self.started.append(pipe_name)
        return StartedProcess(77, self.pid)


def launcher(win32: FakeWin32, starter: FixedStarter | None = None) -> BrokerLauncher:
    native = cast("Win32", win32)
    return BrokerLauncher(
        native, BrokerInstallation(native), starter or FixedStarter(), PlanRules()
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


def open_session(win32: FakeWin32, seqs: list[int]) -> BrokerPipeSession:
    win32.reply(hello(), {"type": "accepted", "seqs": seqs})
    return launcher(win32).open([item(s, decision=ADMIN) for s in seqs])


def test_run_reports_progress_and_the_outcome() -> None:
    win32 = FakeWin32()
    session = open_session(win32, [1])
    win32.reply(
        {"type": "progress", "seq": 1, "status": "running"},
        {
            "type": "result",
            "seq": 1,
            "exitCode": 0,
            "hresult": 0,
            "rebootRequired": False,
            "output": "Successfully installed\x1b[0m",
        },
        chunked=True,
    )
    seen: list[object] = []

    result = session.run(1, seen.append)

    assert result.status is ItemStatus.SUCCEEDED
    assert result.output == "Successfully installed"
    assert len(seen) == 1
    assert win32.written[-1] == {"type": "run", "seq": 1}
    assert not session.accepts(1)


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
        (Outcome(1, 0, 0, False), ItemStatus.SUCCEEDED, False),
        (Outcome(1, 0, 0, True), ItemStatus.SUCCEEDED, True),
        (Outcome(1, -1978334967, -1978334967, False), ItemStatus.SUCCEEDED, True),
        (Outcome(1, -1978334966, 0, False), ItemStatus.FAILED, True),
        (Outcome(1, 1603, 1603, False), ItemStatus.FAILED, False),
    ],
)
def test_outcome_mapping(outcome: Outcome, status: ItemStatus, reboot: bool) -> None:
    result = BrokerPipeSession._result(outcome)

    assert (result.status, result.reboot_required) == (status, reboot)


def test_elevated_starter_uses_the_known_folder_powershell() -> None:
    win32 = FakeWin32()
    native = cast("Win32", win32)

    ElevatedStarter(native, BrokerInstallation(native)).start("wingbay-" + "a" * 32)

    file, parameters = win32.runas[0]
    assert Path(file) == Path("X:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")
    assert '-File "' + str(Path("X:/Program Files/WinGBay/broker.ps1")) + '"' in parameters
    assert "-Pipe wingbay-" + "a" * 32 in parameters


def test_state_reports_missing_mismatched_and_ready(tmp_path: Path) -> None:
    win32 = FakeWin32(root=str(tmp_path) + "/")
    native = cast("Win32", win32)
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


def decoded(parameters: str) -> str:
    return base64.b64decode(parameters.rsplit(" ", 1)[1]).decode("utf-16-le")


def test_install_pins_the_hash_and_verifies_the_result(monkeypatch: pytest.MonkeyPatch) -> None:
    win32 = FakeWin32()
    native = cast("Win32", win32)
    states = iter([BrokerState.READY])
    monkeypatch.setattr(BrokerInstallation, "state", lambda _self: next(states))

    BrokerInstallation(native).install()

    script = decoded(win32.runas[0][1])
    assert f"if ($hash -ne '{SHA}')" in script
    assert "D:PAI(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)(A;OICI;0x1200a9;;;BU)" in script
    assert 99 in win32.closed


def test_install_refuses_when_the_result_is_not_trusted(monkeypatch: pytest.MonkeyPatch) -> None:
    win32 = FakeWin32()
    monkeypatch.setattr(BrokerInstallation, "state", lambda _self: BrokerState.HASH_MISMATCH)

    with pytest.raises(BrokerError, match="hash does not match"):
        BrokerInstallation(cast("Win32", win32)).install()


@pytest.mark.parametrize("code", [2, 1, None])
def test_failed_elevated_steps_raise(code: int | None) -> None:
    win32 = FakeWin32()
    win32.exit_code = code

    with pytest.raises(BrokerError, match="uninstall failed"):
        BrokerInstallation(cast("Win32", win32)).uninstall()


def test_uninstall_removes_only_the_broker_folder() -> None:
    win32 = FakeWin32()

    BrokerInstallation(cast("Win32", win32)).uninstall()

    script = decoded(win32.runas[0][1])
    assert str(Path("X:/Program Files/WinGBay")) in script
    assert "ProgramData" not in script


def test_quotes_are_escaped_for_powershell() -> None:
    assert BrokerInstallation._quote("C:/it's") == "C:/it''s"


def test_audit_log_location() -> None:
    path = BrokerInstallation(cast("Win32", FakeWin32())).audit_log

    assert path == Path("X:/ProgramData/WinGBay/audit.log")


def test_install_timeout_is_generous() -> None:
    assert installation_module.INSTALL_TIMEOUT_MS >= 60_000
