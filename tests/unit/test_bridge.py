"""Bridge client: transport, contract checks, row mapping, and failure handling."""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.support.builders import package
from wingbay.packages import (
    Action,
    BridgeCommand,
    BridgeProcess,
    ElevationRequirement,
    InstallerScope,
    InstallerType,
    PackageDetails,
    PowerShellCatalog,
    ReleaseNotes,
)
from wingbay.packages.adapters import bridge as bridge_module
from wingbay.packages.adapters.bridge import BridgeContract, BridgeRows
from wingbay.packages.core.errors import BridgeError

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


def test_remote_search_asks_network_sources(bridge: BridgeProcess) -> None:
    found = PowerShellCatalog(bridge).search_remote(" Widget ")

    assert [(p.id, p.source, p.available_version) for p in found] == [
        ("Contoso.Widget", "msstore", None)
    ]


def test_blank_search_does_not_call_the_bridge() -> None:
    process = BridgeProcess(["does-not-exist-anywhere"])

    assert PowerShellCatalog(process).search("  ") == []
    assert PowerShellCatalog(process).search_remote("  ") == []


def test_facts_map_to_domain_values(bridge: BridgeProcess) -> None:
    facts = PowerShellCatalog(bridge).facts(Action.UPGRADE, [package()])

    widget = facts["Contoso.Widget"]
    assert widget.elevation is ElevationRequirement.ELEVATES_SELF
    assert widget.installed_scope is InstallerScope.SYSTEM
    assert widget.installed_type is InstallerType.MSI
    assert widget.installer_type is InstallerType.WIX
    assert list(facts) == ["Contoso.Widget"]


def test_versions_map_by_id(bridge: BridgeProcess) -> None:
    assert PowerShellCatalog(bridge).versions([package()]) == {"Contoso.Widget": "2.0"}


def test_installed_versions_of_one_package(bridge: BridgeProcess) -> None:
    assert PowerShellCatalog(bridge).installed_versions("Contoso.Widget") == ("1.0", "Unknown")


def test_versions_for_nothing_skip_the_bridge() -> None:
    assert PowerShellCatalog(BridgeProcess(["does-not-exist-anywhere"])).versions([]) == {}


def test_details_map_manifest_fields(bridge: BridgeProcess) -> None:
    details = PowerShellCatalog(bridge).details(package())

    assert details == PackageDetails("A widget.", "Contoso", None, "MIT")


def test_malformed_details_fail(bridge: BridgeProcess) -> None:
    with pytest.raises(BridgeError):
        PowerShellCatalog(bridge).details(package("Contoso.Malformed"))


def test_releases_drop_rows_without_a_version(bridge: BridgeProcess) -> None:
    assert PowerShellCatalog(bridge).releases(package()) == ("2.0", "1.5")


@pytest.mark.parametrize(("asked", "answered"), [("1.5", "1.5"), (None, "2.0")])
def test_release_notes_keep_their_lines_but_no_escapes(
    bridge: BridgeProcess, asked: str | None, answered: str
) -> None:
    notes = PowerShellCatalog(bridge).release_notes(package(), asked)

    assert notes == ReleaseNotes(answered, "Fixed a crash.\n- Faster.", None)


def test_malformed_release_notes_fail(bridge: BridgeProcess) -> None:
    with pytest.raises(BridgeError):
        PowerShellCatalog(bridge).release_notes(package("Contoso.Malformed"), None)


def test_facts_for_nothing_is_empty(bridge: BridgeProcess) -> None:
    assert PowerShellCatalog(bridge).facts(Action.UPGRADE, []) == {}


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


def test_close_ends_a_read_in_progress_and_starts_no_more() -> None:
    bridge = BridgeProcess([sys.executable, "-c", "import time; time.sleep(60)"])
    errors: list[str] = []

    def read() -> None:
        try:
            bridge.request("list", 60)
        except BridgeError as err:
            errors.append(str(err))

    reader = threading.Thread(target=read)
    reader.start()
    deadline = time.monotonic() + 10
    while bridge.pid is None and time.monotonic() < deadline:
        time.sleep(0.01)
    started = time.monotonic()
    bridge.close()
    reader.join(timeout=10)

    assert not reader.is_alive()
    assert time.monotonic() - started < 10, "closing does not wait for the answer"
    assert len(errors) == 1
    with pytest.raises(BridgeError, match="closed"):
        bridge.request("list", 1)
