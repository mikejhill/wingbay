"""Bridge client: transport, contract checks, row mapping, and failure handling."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

import wingbay.backend.bridge as bridge_module
from tests.support.builders import ProgressLog, item, package
from wingbay.backend.bridge import (
    BridgeCommand,
    BridgeContract,
    BridgeProcess,
    BridgeRows,
    BridgeRunner,
    EventSink,
    PowerShellCatalog,
)
from wingbay.exceptions import BridgeError
from wingbay.models import (
    Action,
    ElevationRequirement,
    InstallerScope,
    InstallerType,
    ItemStatus,
)

STUB = Path(__file__).resolve().parents[1] / "support" / "bridge_stub.py"


def stub(mode: str = "ok") -> BridgeProcess:
    return BridgeProcess([sys.executable, str(STUB), mode])


@pytest.fixture
def bridge() -> Iterator[BridgeProcess]:
    process = stub()
    yield process
    process.close()


def test_command_runs_the_packaged_script_in_windows_powershell() -> None:
    command = BridgeCommand.build("D:/m/Microsoft.WinGet.Client.psd1")

    assert command[0].lower().endswith("windowspowershell\\v1.0\\powershell.exe") or command[
        0
    ].endswith("WindowsPowerShell/v1.0/powershell.exe")
    assert command[command.index("-File") + 1].endswith("bridge.ps1")
    assert command[-2:] == ["-ModulePath", "D:/m/Microsoft.WinGet.Client.psd1"]
    assert BridgeCommand.script().exists()


def test_command_without_module_path() -> None:
    assert "-ModulePath" not in BridgeCommand.build()


def test_installed_maps_rows_and_drops_bad_ones(bridge: BridgeProcess) -> None:
    packages = PowerShellCatalog(bridge).installed()

    assert [p.id for p in packages] == ["Contoso.Widget", "ARP\\Machine\\X64\\Fabrikam"]
    assert packages[0].is_upgradable
    assert packages[1].source is None, "an empty source means local-only"
    assert packages[1].name == "Fabrikam Tool", "escape sequences are stripped"
    assert bridge.hello["module"] == "1.28.240"


def test_search_sends_the_query(bridge: BridgeProcess) -> None:
    assert [p.id for p in PowerShellCatalog(bridge).search(" Widget ")] == ["Contoso.Widget"]


def test_blank_search_does_not_call_the_bridge() -> None:
    process = BridgeProcess(["does-not-exist-anywhere"])

    assert PowerShellCatalog(process).search("  ") == []


def test_facts_map_to_domain_values(bridge: BridgeProcess) -> None:
    facts = PowerShellCatalog(bridge).facts(Action.UPGRADE, [package()])

    widget = facts["Contoso.Widget"]
    assert widget.elevation is ElevationRequirement.ELEVATES_SELF
    assert widget.installed_scope is InstallerScope.SYSTEM
    assert widget.installed_type is InstallerType.MSI
    assert widget.installer_type is InstallerType.WIX
    assert list(facts) == ["Contoso.Widget"]


def test_facts_for_nothing_is_empty(bridge: BridgeProcess) -> None:
    assert PowerShellCatalog(bridge).facts(Action.UPGRADE, []) == {}


def test_runner_reports_progress_and_success(bridge: BridgeProcess, progress: ProgressLog) -> None:
    result = BridgeRunner(bridge).run(item(4), progress)

    assert (result.seq, result.status, result.exit_code) == (4, ItemStatus.SUCCEEDED, 0)
    assert [e.detail for e in progress.events] == ["upgrading"]


def test_runner_maps_failures(bridge: BridgeProcess, progress: ProgressLog) -> None:
    result = BridgeRunner(bridge).run(item(1, pkg=package("Contoso.WillFail")), progress)

    assert result.status is ItemStatus.FAILED
    assert result.exit_code == 1603
    assert "InstallError" in result.message


def test_runner_maps_restart_codes(bridge: BridgeProcess, progress: ProgressLog) -> None:
    result = BridgeRunner(bridge).run(item(1, pkg=package("Contoso.Restart")), progress)

    assert (result.status, result.reboot_required) == (ItemStatus.SUCCEEDED, True)


def test_uninstall_sends_no_version_or_scope(bridge: BridgeProcess, progress: ProgressLog) -> None:
    sent: list[dict[str, object]] = []
    original = bridge.request

    def spy(op: str, timeout: float, on_event: EventSink | None = None, **fields: object) -> object:
        sent.append(fields)
        return original(op, timeout, on_event, **fields)

    bridge.request = spy  # type: ignore[method-assign]
    BridgeRunner(bridge).run(item(1, action=Action.UNINSTALL, target="9.9"), progress)

    assert sent == [{"action": "uninstall", "package": "Contoso.Item1", "source": "winget"}]


@pytest.mark.parametrize(
    ("result", "status"),
    [
        ("junk", ItemStatus.FAILED),
        ({"status": "Ok", "exitCode": True}, ItemStatus.SUCCEEDED),
        ({"status": "Ok", "exitCode": 5}, ItemStatus.FAILED),
        (
            {"status": "NoApplicableUpgrade", "exitCode": 0, "hresult": -1978335189},
            ItemStatus.FAILED,
        ),
    ],
)
def test_result_mapping_edges(result: object, status: ItemStatus) -> None:
    assert BridgeRunner.result(1, result).status is status


def test_hresult_is_described() -> None:
    mapped = BridgeRunner.result(1, {"status": "NoApplicableUpgrade", "hresult": -1978335189})

    assert "no applicable upgrade" in mapped.message


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("old-module", "too old"),
        ("start-error", "not installed"),
        ("bad-protocol", "protocol 9"),
    ],
)
def test_contract_failures_stop_at_hello(mode: str, message: str) -> None:
    process = stub(mode)

    with pytest.raises(BridgeError, match=message):
        PowerShellCatalog(process).installed()
    process.close()


def test_a_crash_reports_stderr_and_the_next_call_restarts() -> None:
    process = stub("crash")
    catalog = PowerShellCatalog(process)

    with pytest.raises(BridgeError, match="catalog unavailable"):
        catalog.installed()
    assert catalog.search("Again"), "a fresh process serves the next request"
    process.close()


def test_a_hang_times_out_and_kills_the_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bridge_module, "LIST_TIMEOUT", 1.0)
    process = stub("hang")

    with pytest.raises(BridgeError, match="did not answer 'list'"):
        PowerShellCatalog(process).installed()
    process.close()


def test_noise_and_stale_lines_are_ignored() -> None:
    process = stub("noisy")

    assert PowerShellCatalog(process).search("Quiet")
    process.close()


def test_bridge_errors_are_reported(bridge: BridgeProcess) -> None:
    with pytest.raises(BridgeError, match="simulated failure"):
        bridge.request("error", 5.0)


def test_unstartable_bridge_is_a_bridge_error() -> None:
    with pytest.raises(BridgeError, match="Cannot start"):
        BridgeProcess(["does-not-exist-anywhere"]).request("list", 5.0)


def test_close_is_safe_twice(bridge: BridgeProcess) -> None:
    bridge.request("list", 5.0)

    bridge.close()
    bridge.close()


@pytest.mark.parametrize(
    "value",
    ["", "x", None, [1]],
)
def test_contract_rejects_malformed_hello(value: object) -> None:
    with pytest.raises(BridgeError):
        BridgeContract.check(value if value != "" else {})


def test_version_parsing() -> None:
    assert BridgeContract.version("1.28.240") == (1, 28, 240)
    assert BridgeContract.version("abc") == (0,)


def test_rows_must_be_a_list() -> None:
    assert BridgeRows.rows(None) == []
    with pytest.raises(BridgeError, match="malformed list"):
        BridgeRows.rows({"a": 1})
