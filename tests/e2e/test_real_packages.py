"""Install, upgrade, pin, and uninstall real packages through Wingbay (ADR-0028).

Runs only with ``WINGBAY_E2E_INSTALL=1``. It is safe on a PC in use: it stops
before any change if a test package is already installed, removes what it
installed even when it fails, and checks that other packages and pins stayed.
Settings, history, and logs go to temporary folders (``tests/conftest.py``).

On a PC in use, only portable packages change: no installer runs, so nothing can
ask for administrator rights. ``WINGBAY_E2E_THROWAWAY=1`` adds a setup program
and the installed broker, for a machine that is thrown away afterwards.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from typing import Final

import pytest
from textual.pilot import Pilot
from textual.widgets import DataTable

from tests.support.real_pc import ADMIN, HYPERFINE, SD, SETUP, PcState, RealPackage, Wingbay, Winget
from wingbay.__main__ import Backends
from wingbay.broker import BrokerInstallation, Win32
from wingbay.pins import PinKind, WingetPins
from wingbay.runs import ItemStatus, RunSummary, WindowsInstallerGate
from wingbay.settings import AppPaths, SettingsLoader
from wingbay.tui.app import WingbayApp
from wingbay.tui.model import Load
from wingbay.tui.screens.confirm import ConfirmUninstall
from wingbay.tui.screens.main import MainScreen
from wingbay.tui.screens.notice import NoticeDialog
from wingbay.tui.screens.pin import PinDialog
from wingbay.tui.screens.review import ReviewScreen
from wingbay.tui.screens.risk import RiskDialog
from wingbay.tui.screens.summary import SummaryScreen

INSTALL = os.environ.get("WINGBAY_E2E_INSTALL") == "1"
THROWAWAY = os.environ.get("WINGBAY_E2E_THROWAWAY") == "1"

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(sys.platform != "win32", reason="WinGet runs on Windows only"),
    pytest.mark.skipif(not INSTALL, reason="set WINGBAY_E2E_INSTALL=1 to change real packages"),
]

LOAD_SECONDS = 180
RUN_SECONDS = 600

throwaway = pytest.mark.skipif(
    not THROWAWAY, reason="set WINGBAY_E2E_THROWAWAY=1 on a machine that is thrown away"
)


def borrow(*packages: RealPackage) -> Iterator[None]:
    """Let a test install ``packages``, then put the PC back and check the rest of it."""
    for package in packages:
        if Winget.version(package) is not None or package.programs():
            pytest.skip(f"{package.id} is already installed here; the test never touches it")
    if (busy := WindowsInstallerGate().busy()) is not None:
        pytest.fail(f"{busy}; Wingbay would wait for it. Finish it, then run this again.")
    before = PcState.read()
    try:
        yield
    finally:
        for package in packages:
            Winget.remove(package)
    after = PcState.read()
    assert before.ids <= after.ids, f"other packages are gone: {before.ids - after.ids}"
    assert before.pins == after.pins, "other pins are as they were"


@pytest.fixture
def portable_packages() -> Iterator[None]:
    yield from borrow(SD, HYPERFINE)


@pytest.fixture
def package(request: pytest.FixtureRequest) -> Iterator[RealPackage]:
    """One test package, borrowed for the test."""
    chosen = {found.id: found for found in (SD, SETUP)}[request.param]
    borrowed = borrow(chosen)
    next(borrowed)
    yield chosen
    next(borrowed, None)


@pytest.mark.parametrize(
    "package",
    [pytest.param(SD.id, id="portable"), pytest.param(SETUP.id, id="setup", marks=throwaway)],
    indirect=True,
)
def test_the_cli_upgrades_uninstalls_and_installs(package: RealPackage) -> None:
    Winget.install_old(package)
    row = Wingbay.listed(package)
    assert row["installed"] == package.old
    newest = row["available"]
    assert newest is not None, "the older version shows an update"

    assert Wingbay.change("upgrade", package) == ["done"]
    assert Winget.version(package) == newest
    assert package.programs(), "the upgrade kept the package for this user"

    refused = Wingbay.run("uninstall", package.id, "--yes")
    assert refused.returncode == 4, "an uninstall needs its own confirmation"
    assert Winget.version(package) == newest

    Wingbay.change("uninstall", package, "--confirm-uninstall")
    assert Winget.version(package) is None
    assert package.programs() == [], "the program file is gone"

    Wingbay.change("install", package)
    assert Winget.version(package) == newest
    assert package.programs(), "the program file is back"

    lines = Wingbay.run("history", "--json").stdout.splitlines()
    steps = [json.loads(line) for line in lines]
    assert [step["action"] for step in steps] == ["install", "uninstall", "upgrade"]
    assert {step["package_id"] for step in steps} == {package.id}


class App:
    """The interactive view over the real WinGet, driven by keys."""

    def __init__(self, pilot: Pilot[int]) -> None:
        self.pilot = pilot

    @property
    def main(self) -> MainScreen:
        """The main screen, wherever it is in the stack."""
        return next(s for s in self.pilot.app.screen_stack if isinstance(s, MainScreen))

    @property
    def grid(self) -> DataTable[str]:
        """The package grid."""
        return self.main.query_one("#grid", DataTable)

    async def until(self, ready: Callable[[], bool], seconds: float, what: str) -> None:
        """Wait for ``ready`` while the app runs."""
        deadline = time.monotonic() + seconds
        while not ready():
            assert time.monotonic() < deadline, f"no {what} after {seconds:.0f}s"
            await self.pilot.pause(0.1)

    async def loaded(self) -> None:
        """Wait until the installed packages show."""
        await self.until(
            lambda: (
                isinstance(self.pilot.app.screen, MainScreen)
                and self.main.state.load is Load.LOADED
                and self.main.state.pins_load is Load.LOADED
            ),
            LOAD_SECONDS,
            "package list",
        )
        await self.pilot.pause()

    async def highlight(self, package: RealPackage) -> None:
        """Put the cursor on a package of the grid."""
        self.grid.move_cursor(row=self.grid.get_row_index(package.id))
        await self.pilot.pause()

    async def pin(self, package: RealPackage, *keys: str) -> None:
        """Open the pin dialog for ``package`` and answer it."""
        await self.highlight(package)
        await self.pilot.press("P")
        await self.until(lambda: self._showing(PinDialog), 10, "pin dialog")
        await self.pilot.press(*keys, "enter")
        await self.until(lambda: self._showing(MainScreen), 10, "main screen")

    async def run_queue(self) -> RunSummary:
        """Review and run the queue, answering each dialog as a user who agrees."""
        await self.pilot.press("enter")
        await self.until(lambda: self._showing(ReviewScreen), LOAD_SECONDS, "Review")
        review = self.pilot.app.screen
        assert isinstance(review, ReviewScreen)
        planned = {item.package.id for item in review.proposal.plan.items}
        assert planned <= {SD.id, HYPERFINE.id}, "the plan holds only test packages"
        assert review.proposal.expected_prompts == 0, "nobody may be there to answer UAC"
        await self.pilot.press("enter")
        answered: set[object] = set()

        def finished() -> bool:
            screen = self.pilot.app.screen
            return isinstance(screen, SummaryScreen) and screen.is_mounted

        deadline = time.monotonic() + RUN_SECONDS
        while not finished():
            assert time.monotonic() < deadline, "the run finished in time"
            screen = self.pilot.app.screen
            asks = isinstance(screen, NoticeDialog | RiskDialog | ConfirmUninstall)
            if asks and screen.is_mounted and screen not in answered:
                answered.add(screen)
                await self.pilot.press("right", "enter")
            await self.pilot.pause(0.1)
        screen = self.pilot.app.screen
        assert isinstance(screen, SummaryScreen)
        summary = screen.summary
        await self.pilot.press("escape")
        await self.loaded()
        return summary

    def _showing(self, kind: type[object]) -> bool:
        return isinstance(self.pilot.app.screen, kind) and self.pilot.app.screen.is_mounted


@pytest.mark.usefixtures("portable_packages")
async def test_the_app_pins_upgrades_and_uninstalls_from_its_queue() -> None:
    await asyncio.to_thread(Winget.install_old, SD)
    await asyncio.to_thread(Winget.install_old, HYPERFINE)
    settings = SettingsLoader.load(None)
    backend = Backends.real(settings, AppPaths.resolve())
    try:
        view = WingbayApp(backend.service, release=backend.close)
        async with view.run_test(size=(140, 40)) as pilot:
            app = App(pilot)
            await app.loaded()

            await app.pin(SD, "2")
            assert_all_succeeded(await app.run_queue(), steps=1)
            assert pin_kinds().get(SD.id) is PinKind.BLOCKING

            await app.highlight(SD)
            await pilot.press("u")
            assert len(app.main.state.queue) == 0, "a Blocking pin refuses the upgrade"
            await app.pin(SD)
            for package in (SD, HYPERFINE):
                await app.highlight(package)
                await pilot.press("u")
            assert_all_succeeded(await app.run_queue(), steps=3)
            assert SD.id not in pin_kinds()
            assert await asyncio.to_thread(Winget.version, SD) != SD.old
            assert await asyncio.to_thread(Winget.version, HYPERFINE) != HYPERFINE.old

            for package in (SD, HYPERFINE):
                await app.highlight(package)
                await pilot.press("r")
            assert_all_succeeded(await app.run_queue(), steps=2)
            assert SD.programs() + HYPERFINE.programs() == []
    finally:
        backend.close()


def assert_all_succeeded(summary: RunSummary, *, steps: int) -> None:
    """Every step of the run worked; otherwise show what the Run screen showed."""
    assert summary.count(ItemStatus.SUCCEEDED) == steps, "\n".join(summary.transcript)


def pin_kinds() -> dict[str, PinKind]:
    """The kind of each pin in WinGet's own store."""
    return {pin.package_id: pin.kind for pin in WingetPins().pins()}


@pytest.fixture
def admin_package() -> Iterator[None]:
    yield from borrow(ADMIN)


@throwaway
@pytest.mark.usefixtures("admin_package")
def test_the_installed_broker_runs_an_administrator_package() -> None:
    installation = BrokerInstallation(Win32())
    if installation.home.exists():
        pytest.skip("a broker is already installed here; the test never touches it")
    try:
        done = Wingbay.run("broker", "install")
        assert "Broker: Ready" in done.stdout, done.stdout + done.stderr

        Wingbay.change("install", ADMIN, prompts=1)
        assert ADMIN.programs(), "the program is in Program Files"
        Wingbay.change("uninstall", ADMIN, "--confirm-uninstall", prompts=1)
        assert ADMIN.programs() == []

        steps = [json.loads(row) for row in Wingbay.run("history", "--json").stdout.splitlines()]
        assert [(s["action"], s["route"]) for s in steps] == [
            ("uninstall", "broker"),
            ("install", "broker"),
        ]
        assert ADMIN.id in installation.audit_log.read_text(encoding="utf-8", errors="replace")
    finally:
        removed = Wingbay.run("broker", "uninstall")
    assert "Broker: Not Installed" in removed.stdout, removed.stdout + removed.stderr


class SideBySide:
    """Two versions of GoLand as Windows lists them, with nothing installed.

    Each release registers under its own name, so WinGet finds several installed
    versions of one package. Each entry's uninstaller only deletes the entry.
    Windows holds the build number; WinGet shows the release it belongs to.
    """

    ID: Final = "JetBrains.GoLand"
    NEW: Final = "2025.1.1"
    OLD: Final = "2024.3.5"
    BUILDS: Final = {NEW: "251.25410.140", OLD: "243.26053.20"}
    NAMES: Final = {version: f"GoLand {version}" for version in (NEW, OLD)}
    KEY: Final = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall"

    @classmethod
    def register(cls) -> None:
        """Add both entries."""
        for version, name in cls.NAMES.items():
            remove = f'C:\\Windows\\System32\\reg.exe delete "{cls.KEY}\\{name}" /f'
            values = {
                "DisplayName": name,
                "DisplayVersion": cls.BUILDS[version],
                "Publisher": "JetBrains s.r.o.",
                "UninstallString": remove,
                "QuietUninstallString": remove,
            }
            for value, data in values.items():
                cls._reg("add", f"{cls.KEY}\\{name}", "/v", value, "/d", data, "/f", check=True)

    @classmethod
    def clear(cls) -> None:
        """Delete whatever entries are left."""
        for name in cls.NAMES.values():
            cls._reg("delete", f"{cls.KEY}\\{name}", "/f", check=False)

    @classmethod
    def left(cls) -> list[str]:
        """The versions that still have an entry."""
        return [
            version
            for version, name in cls.NAMES.items()
            if cls._reg("query", f"{cls.KEY}\\{name}", check=False) == 0
        ]

    @staticmethod
    def _reg(*args: str, check: bool) -> int:
        command = [r"C:\Windows\System32\reg.exe", *args]
        return subprocess.run(command, check=check, capture_output=True).returncode  # noqa: S603 - fixed arguments


@pytest.fixture
def side_by_side() -> Iterator[None]:
    if Winget.run("list", "--exact", "--id", SideBySide.ID).returncode == 0:
        pytest.skip(f"{SideBySide.ID} is already installed here; the test never touches it")
    SideBySide.register()
    try:
        yield
    finally:
        SideBySide.clear()


@throwaway
@pytest.mark.usefixtures("side_by_side")
def test_an_uninstall_removes_only_the_chosen_version() -> None:
    flags = ("--yes", "--confirm-uninstall")

    refused = Wingbay.run("uninstall", SideBySide.ID, *flags)
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert f"2 versions installed ({SideBySide.NEW}, {SideBySide.OLD})" in refused.stderr
    assert SideBySide.left() == [SideBySide.NEW, SideBySide.OLD]

    done = Wingbay.run("uninstall", SideBySide.ID, "--version", SideBySide.OLD, *flags)
    assert done.returncode == 0, done.stdout + done.stderr
    assert SideBySide.left() == [SideBySide.NEW]
