"""CPU and time budgets against the real WinGet (ADR-0012, ADR-0013).

Run with ``uv run poe e2e``. Without ``WINGBAY_E2E_INSTALL=1`` these tests only
start the bridge, leave it idle, and list packages. With it they also install
and then remove one pinned, portable, user-scope package (``jqlang.jq``),
pinning and unpinning it in between; CI does that on a throwaway runner.
``WINGBAY_E2E_BASELINE=1`` adds the old module-cmdlet path for comparison; it
records numbers and asserts nothing.

Every measurement is appended to ``reports/perf.json``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.support.process_cpu import ProcessCpu
from tests.support.real_pc import RealPackage, Winget
from wingbay.packages import (
    Action,
    BridgeCommand,
    BridgeProcess,
    InstallerScope,
    Package,
    PowerShellCatalog,
    WingetShow,
)
from wingbay.pins import Pin, PinKind, WingetPins
from wingbay.planning import PlanItem, Request, Route
from wingbay.planning.models import RouteDecision, RouteReason
from wingbay.risks import WingetSettingsProbe
from wingbay.runs import (
    ItemStatus,
    PackageService,
    PortableProcesses,
    Progress,
    WindowsRestart,
    WingetInstalled,
    WingetRunner,
)

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(sys.platform != "win32", reason="WinGet runs on Windows only"),
]

INSTALL = os.environ.get("WINGBAY_E2E_INSTALL") == "1"
BASELINE = os.environ.get("WINGBAY_E2E_BASELINE") == "1"
REPORT = Path("reports") / "perf.json"

# The test package and why it is safe: see ADR-0013.
TEST_PACKAGE = Package("jqlang.jq", "jq", source="winget")
TEST_VERSION = "1.8.1"
# Portable packages that Review reads; nothing installs them here.
REVIEW_PACKAGES = ("jqlang.jq", "chmln.sd", "sharkdp.hyperfine")

# Budgets. CPU is for Wingbay's own processes, not for winget or the installer.
IDLE_SECONDS = 10.0
IDLE_CPU = 0.25  # an idle bridge blocks on stdin
LIST_WALL = 120.0
LIST_CPU = 60.0
RUN_WALL = 300.0
REVIEW_WALL = 1.0  # a prepared Review only checks this PC: programs, broker, restart
RUN_CPU = 5.0  # the relay waits on a queue; it must not spin


class Report:
    """Append measurements so CI can publish them."""

    @staticmethod
    def add(name: str, **values: float | str) -> None:
        REPORT.parent.mkdir(exist_ok=True)
        rows = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.is_file() else []
        rows.append({"name": name, **values})
        REPORT.write_text(json.dumps(rows, indent=2), encoding="utf-8")
        print(f"\nperf {name}: {values}")  # noqa: T201 - shown with -s in CI logs


@pytest.fixture(scope="module")
def bridge() -> Iterator[BridgeProcess]:
    process = BridgeProcess(BridgeCommand.build())
    try:
        PowerShellCatalog(process).search("jqlang.jq")  # start it and warm the module
        yield process
    finally:
        process.close()


def bridge_cpu(bridge: BridgeProcess) -> float:
    assert bridge.pid is not None, "the bridge is running"
    return ProcessCpu.seconds(bridge.pid)


def test_idle_bridge_uses_no_cpu(bridge: BridgeProcess) -> None:
    before = bridge_cpu(bridge)
    time.sleep(IDLE_SECONDS)
    used = bridge_cpu(bridge) - before

    Report.add("bridge idle", seconds=IDLE_SECONDS, cpu=round(used, 3))
    assert used < IDLE_CPU, f"idle bridge used {used:.2f}s CPU in {IDLE_SECONDS:.0f}s"


def test_listing_installed_packages_stays_in_budget(bridge: BridgeProcess) -> None:
    catalog = PowerShellCatalog(bridge)
    before, start = bridge_cpu(bridge), time.monotonic()
    packages = catalog.installed()
    wall, used = time.monotonic() - start, bridge_cpu(bridge) - before

    Report.add("list installed", packages=len(packages), wall=round(wall, 2), cpu=round(used, 2))
    assert packages
    assert wall < LIST_WALL
    assert used < LIST_CPU


def test_a_prepared_review_opens_at_once(bridge: BridgeProcess) -> None:
    """Read-only: what Enter waits for, without and with reading ahead (ADR-0044)."""
    service = PackageService(
        PowerShellCatalog(bridge),
        WingetRunner(),
        settings_probe=WingetSettingsProbe(),
        dependency_reader=WingetShow(),
        processes=PortableProcesses(),
        installed_state=WingetInstalled(),
        restart_state=WindowsRestart(),
    )
    service.installed()
    requests = [
        Request(Package(package_id, package_id, source="winget"), Action.INSTALL)
        for package_id in REVIEW_PACKAGES
    ]
    start = time.monotonic()
    service.prepare(requests)
    read, start = time.monotonic() - start, time.monotonic()
    proposal = service.propose(requests)
    prepared = time.monotonic() - start

    Report.add("open review", reads=round(read, 2), prepared=round(prepared, 3))
    assert len(proposal.plan) >= len(requests)
    assert prepared < REVIEW_WALL


def plan_item(action: Action) -> PlanItem:
    decision = RouteDecision(Route.USER, RouteReason.USER_SCOPE)
    version = TEST_VERSION if action is Action.INSTALL else None
    return PlanItem(1, action, TEST_PACKAGE, decision, version, InstallerScope.USER)


def run_measured(
    action: Action, log_dir: Path
) -> tuple[ItemStatus, float, float, list[str], str | None]:
    lines: list[str] = []

    def keep(event: Progress) -> None:
        if event.output:
            lines.append(event.output)

    log = str(log_dir / f"{action}.installer.log")
    cpu, start = time.process_time(), time.monotonic()
    result = WingetRunner().run(plan_item(action), keep, log)
    wall, used = time.monotonic() - start, time.process_time() - cpu
    return result.status, wall, used, lines, result.winget_log


@pytest.mark.skipif(not INSTALL, reason="set WINGBAY_E2E_INSTALL=1 to install and remove jq")
def test_install_and_uninstall_a_safe_package_stays_in_budget(tmp_path: Path) -> None:
    skip_if_installed()
    status, wall, cpu, lines, winget_log = run_measured(Action.INSTALL, tmp_path)
    Report.add("winget.exe install jq", wall=round(wall, 2), cpu=round(cpu, 3))
    assert status is ItemStatus.SUCCEEDED, "\n".join(lines)
    assert any(line.startswith("Download took ") for line in lines), "phases are timed"
    assert winget_log is not None, "WinGet's diagnostic log for the install was found"
    log_text = Path(winget_log).read_text(encoding="utf-8", errors="replace")
    assert any(line.startswith("WinGet log: ") for line in lines), (
        "log highlights are relayed\n--- relayed ---\n"
        + "\n".join(lines)
        + "\n--- log head ---\n"
        + "\n".join(log_text.splitlines()[:60])
    )

    pins_round_trip()

    status, wall_out, cpu_out, lines, _ = run_measured(Action.UNINSTALL, tmp_path)
    Report.add("winget.exe uninstall jq", wall=round(wall_out, 2), cpu=round(cpu_out, 3))
    assert status is ItemStatus.SUCCEEDED, "\n".join(lines)

    assert wall < RUN_WALL
    assert wall_out < RUN_WALL
    assert cpu < RUN_CPU, f"the relay used {cpu:.2f}s CPU while installing"
    assert cpu_out < RUN_CPU, f"the relay used {cpu_out:.2f}s CPU while uninstalling"


def skip_if_installed() -> None:
    """Never remove a copy that was here before the test."""
    if Winget.version(RealPackage(TEST_PACKAGE.id, TEST_VERSION, "")) is not None:
        pytest.skip(f"{TEST_PACKAGE.id} is already installed here; the test never touches it")


def pins_round_trip() -> None:
    """Pin the installed test package with a range, read it back, and unpin it."""
    store = WingetPins()
    installed = Package(TEST_PACKAGE.id, TEST_PACKAGE.name, TEST_VERSION, source="winget")

    added = store.add(installed, PinKind.GATING, "1.8.*")
    assert added.ok, added.message
    pins = {pin.package_id: pin for pin in store.pins()}
    assert pins.get(TEST_PACKAGE.id) == Pin(TEST_PACKAGE.id, PinKind.GATING, "winget", "1.8.*")

    removed = store.remove(pins[TEST_PACKAGE.id])
    assert removed.ok, removed.message
    assert TEST_PACKAGE.id not in {pin.package_id for pin in store.pins()}


def test_the_pin_store_is_readable() -> None:
    pins = WingetPins().pins()

    Report.add("pins read", pins=len(pins))
    assert all(pin.package_id for pin in pins)


@pytest.mark.parametrize(
    ("package_id", "publisher", "site"),
    [
        ("Amazon.AWSCLI", "Amazon", "awscli.amazonaws.com"),
        (TEST_PACKAGE.id, "jq", "github.com/jqlang/jq"),
    ],
)
def test_real_packages_name_their_publisher_and_download_site(
    bridge: BridgeProcess, package_id: str, publisher: str, site: str
) -> None:
    catalog = PowerShellCatalog(bridge)
    found = next(p for p in catalog.search(package_id) if p.id == package_id)

    details = catalog.details(found)
    entry = WingetShow().read(found.id, source=found.source)

    assert publisher in (details.publisher or "")
    assert entry is not None
    assert entry.download_site == site


CMDLET_SCRIPT = """
$ErrorActionPreference = 'Stop'
Import-Module Microsoft.WinGet.Client
$r = Install-WinGetPackage -Id jqlang.jq -Version {version} -Source winget -MatchOption Equals `
    -Mode Silent -Scope User
"install: $($r.Status)"
$r = Uninstall-WinGetPackage -Id jqlang.jq -Source winget -MatchOption Equals -Mode Silent
"uninstall: $($r.Status)"
"""


@pytest.mark.skipif(not (INSTALL and BASELINE), reason="baseline runs only when asked")
def test_baseline_module_cmdlets_for_comparison() -> None:
    skip_if_installed()
    script = CMDLET_SCRIPT.format(version=TEST_VERSION)
    command = [str(BridgeCommand.powershell()), "-NoProfile", "-NonInteractive", "-Command", script]
    start = time.monotonic()
    process = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)  # noqa: S603 - a fixed command with no user input
    cpu = 0.0
    while process.poll() is None:
        try:
            cpu = ProcessCpu.seconds(process.pid)
        except OSError:
            break
        time.sleep(0.25)
    output = process.communicate()[0]
    wall = time.monotonic() - start

    Report.add("module cmdlets install+uninstall jq", wall=round(wall, 2), cpu=round(cpu, 2))
    print(output)  # noqa: T201 - the measurements are for the test log
