"""UX contract: one test per promise in docs/design/ux-contract.md, driven through Pilot."""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, cast, override

import pytest
from rich.cells import cell_len
from textual.content import Content
from textual.geometry import Region
from textual.pilot import Pilot
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Button, DataTable, Input, RadioButton, Static
from textual.widgets.data_table import ColumnKey
from textual.worker import WorkerCancelled

from tests.support.builders import package
from tests.support.desktop import RecordingDesktop
from tests.support.title_case import TitleCase
from wingbay import labels, messages
from wingbay.__main__ import Application
from wingbay.broker import BrokerAdmin
from wingbay.cli import Cli, ExitCode, Parser
from wingbay.demo import (
    FakeBrokerGateway,
    FakeCatalog,
    FakeInstalled,
    FakePins,
    FakeRunner,
    FakeSettingsProbe,
    FakeWorld,
    MemoryAcknowledgements,
    MemoryHistory,
)
from wingbay.demo.world import FakeEntry, FakeManifests
from wingbay.history import HistoryEntry
from wingbay.packages import (
    Action,
    CatalogEntry,
    Dependency,
    InstallerFacts,
    Package,
    PackageDetails,
    ReleaseHistory,
    ReleaseNotes,
)
from wingbay.pins import Pin, PinKind
from wingbay.planning import PinRequest, PlanItem, Request, Route, Step, UnknownRoutePolicy
from wingbay.risks import RiskySetting
from wingbay.runs import (
    INSTALLER_NOTICE,
    BrokerError,
    BrokerProblem,
    BrokerState,
    CancelToken,
    FileJournal,
    ItemResult,
    ItemStatus,
    PackageService,
    Progress,
    ProgressSink,
    Proposal,
    RunSummary,
)
from wingbay.settings import ConfigurationError
from wingbay.shared import AppError, DisplayText
from wingbay.tui.app import WingbayApp
from wingbay.tui.model import GridState, Load, TypeFilter
from wingbay.tui.preferences import Preferences
from wingbay.tui.screens import run as run_screen
from wingbay.tui.screens.broker import BrokerDialog, BrokerLostDialog
from wingbay.tui.screens.confirm import ConfirmUninstall, InstalledVersions, VersionList
from wingbay.tui.screens.details import LOADING_NOTES, DetailsDialog
from wingbay.tui.screens.dialog import ButtonDialog
from wingbay.tui.screens.help import GLOBAL, KEYS, HelpScreen
from wingbay.tui.screens.history import LOG_GONE, HistoryLogScreen, HistoryScreen
from wingbay.tui.screens.log import LogScreen
from wingbay.tui.screens.main import (
    ALL_INSTALLED,
    CLEAR_HINT,
    NO_MATCH,
    NOTHING_FOUND,
    SEARCH_PROMPT,
    MainScreen,
)
from wingbay.tui.screens.notice import NoticeDialog
from wingbay.tui.screens.pin import PinDialog
from wingbay.tui.screens.pinned import ConfirmPinned
from wingbay.tui.screens.review import ReviewScreen
from wingbay.tui.screens.risk import RiskDialog
from wingbay.tui.screens.run import RunScreen
from wingbay.tui.screens.settings import BrokerSetupDialog, SettingsScreen
from wingbay.tui.screens.summary import SummaryScreen
from wingbay.tui.themes import BLACK, DARK, LIGHT
from wingbay.tui.widgets import (
    LOADING_DELAY,
    FitTable,
    LiveLog,
    LoadingBar,
    LoadingPanel,
    MessageLine,
)

pytestmark = pytest.mark.ux

SIZE = (120, 36)


class Rig:
    """A fake world, its service, and a TUI app over them."""

    def __init__(
        self,
        *,
        world: FakeWorld | None = None,
        broker: BrokerState = BrokerState.READY,
        runner: FakeRunner | None = None,
        logs: Path | None = None,
    ) -> None:
        self.world = world or FakeWorld.generate(40)
        self.gateway = FakeBrokerGateway(self.world, broker)
        self.runner = runner or FakeRunner(self.world)
        journal = None if logs is None else (lambda: FileJournal(logs))
        self.pins = FakePins(self.world)
        self.probe = FakeSettingsProbe()
        # The installer notice has its own tests (UX-41); the rest start past it.
        self.acknowledgements = MemoryAcknowledgements(INSTALLER_NOTICE)
        self.history = MemoryHistory()
        self.service = PackageService(
            FakeCatalog(self.world),
            self.runner,
            self.gateway,
            journal=journal,
            pin_store=self.pins,
            settings_probe=self.probe,
            acknowledgements=self.acknowledgements,
            history_store=self.history,
            installed_state=FakeInstalled(self.world),
        )
        self.desktop = RecordingDesktop()
        self.app = WingbayApp(self.service, demo=True, desktop=self.desktop)

    def snapshot(self) -> dict[str, tuple[str | None, bool]]:
        """Installed ids with their versions and upgradability."""
        return {
            i: (e.package.installed_version, e.package.is_upgradable)
            for i, e in self.world.installed.items()
        }


async def settle(pilot: Pilot[int]) -> None:
    """Wait for background workers and pending messages."""
    for _ in range(3):
        with contextlib.suppress(WorkerCancelled):
            await pilot.app.workers.wait_for_complete()
        await pilot.pause()


def main_screen(app: WingbayApp) -> MainScreen:
    for screen in app.screen_stack:
        if isinstance(screen, MainScreen):
            return screen
    msg = "main screen not mounted"
    raise AssertionError(msg)


async def wait_for(
    pilot: Pilot[int],
    predicate: Callable[[], bool],
    timeout: float = 5,
    *,
    then_settle: bool = True,
) -> None:
    """Poll ``predicate`` while the app runs, then let pending work finish."""
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            msg = "condition not reached"
            raise AssertionError(msg)
        await pilot.pause(0.02)
    if then_settle:
        await settle(pilot)


def wait_until(predicate: Callable[[], bool], timeout: float = 5) -> None:
    """Poll ``predicate`` from a thread, without an app; give up quietly after ``timeout``."""
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.02)


def showing(app: WingbayApp, kind: type[Screen[Any]]) -> bool:
    """Whether ``kind`` is on top and mounted, so its widgets can be queried."""
    return isinstance(app.screen, kind) and app.screen.is_mounted


def summary_of(app: WingbayApp) -> RunSummary:
    screen = app.screen
    assert isinstance(screen, SummaryScreen), f"expected Summary, got {type(screen).__name__}"
    return screen.summary


def static_text(app: WingbayApp, selector: str) -> str:
    return str(app.screen.query_one(selector, Static).render())


async def open_review(pilot: Pilot[int], *keys: str, then: str = "enter") -> ReviewScreen:
    """Press ``keys`` on the main screen, then ``then`` (Enter), and return Review."""
    await settle(pilot)
    await pilot.press(*keys, then)
    await settle(pilot)
    screen = pilot.app.screen
    assert isinstance(screen, ReviewScreen), f"expected Review, got {type(screen).__name__}"
    return screen


def upgradable_ids(world: FakeWorld) -> list[str]:
    return [e.package.id for e in world.installed.values() if e.package.is_upgradable]


def grid(app: WingbayApp) -> DataTable[str]:
    """The package grid on the main screen."""
    return main_screen(app).query_one("#grid", DataTable)


def grid_state(app: WingbayApp) -> GridState:
    return main_screen(app).state


def column(table: DataTable[str], key: str) -> list[str]:
    """Every value in one column, top to bottom."""
    return [str(value) for value in table.get_column(key)]


async def show_type(pilot: Pilot[int], kind: TypeFilter) -> None:
    """Press the number key of one Type filter."""
    await pilot.press(str(list(TypeFilter).index(kind) + 1))
    await pilot.pause()


async def highlight(pilot: Pilot[int], app: WingbayApp, package_id: str) -> None:
    table = grid(app)
    table.move_cursor(row=table.get_row_index(package_id))
    await pilot.pause()


# UX-01


class GatedCatalog(FakeCatalog):
    """FakeCatalog whose installed list waits until the test opens the gate."""

    def __init__(self, world: FakeWorld) -> None:
        super().__init__(world)
        self.gate = threading.Event()

    @override
    def installed(self) -> list[Package]:
        assert self.gate.wait(10), "the test never opened the catalog gate"
        return super().installed()


async def test_ux_01_first_frame_and_background_load() -> None:
    rig = Rig()
    catalog = GatedCatalog(rig.world)
    rig.service = PackageService(catalog, rig.runner, rig.gateway)
    rig.app = WingbayApp(rig.service, demo=True)

    async with rig.app.run_test(size=SIZE) as pilot:
        try:
            await pilot.pause()
            table = grid(rig.app)
            assert empty_text(rig.app) == "Loading installed packages…"
            assert not static_text(rig.app, "#info"), "said once, in the grid"
            assert table.has_focus, "the list has focus before it has rows"
            theme = rig.app.theme
            await pilot.press("t")
            assert rig.app.theme != theme, "keys work while the list loads"
            await pilot.press("slash", "escape")
            assert table.has_focus, "Escape returns to the empty list"
        finally:
            catalog.gate.set()
        await settle(pilot)
        assert table.has_focus
        assert table.row_count > 0


class NoUpdatesCatalog(GatedCatalog):
    """A gated catalog whose installed packages are all up to date."""

    @override
    def installed(self) -> list[Package]:
        return [replace(p, available_version=None) for p in super().installed()]


class BrokenCatalog(FakeCatalog):
    """A catalog that cannot read the installed packages."""

    @override
    def installed(self) -> list[Package]:
        msg = "the WinGet module did not answer"
        raise AppError(msg)


AVAILABLE_PROMPT = "Press / and type to find packages that are not installed."
ALL_PROMPT = "Press / and type to search installed and available packages."


def empty_text(app: WingbayApp) -> str | None:
    """What the grid says it is waiting for, or why it is empty; None when it says nothing."""
    waiting = main_screen(app).query_one(LoadingPanel).text
    if waiting is not None:
        return waiting
    empty = main_screen(app).query_one("#empty", Static)
    return str(empty.render()) if empty.display else None


async def empty_for(pilot: Pilot[int], app: WingbayApp, kind: TypeFilter) -> str | None:
    """The empty-state text under one Type filter (set directly: keys wait while loading)."""
    main_screen(app).action_show_type(kind.value)
    await pilot.pause()
    return empty_text(app)


async def test_ux_01_lists_say_loading_until_they_load() -> None:
    rig = Rig()
    catalog = NoUpdatesCatalog(rig.world)
    rig.app = WingbayApp(PackageService(catalog, rig.runner, rig.gateway), demo=True)

    async with rig.app.run_test(size=SIZE) as pilot:
        try:
            await pilot.pause()
            table = grid(rig.app)
            await wait_for(
                pilot,
                lambda: empty_text(rig.app) == "Loading installed packages…",
                then_settle=False,
            )
            assert table.has_focus, "the list has focus before it has rows"
            theme = rig.app.theme
            await pilot.press("t")
            assert rig.app.theme != theme, "keys work while the list loads"
            await pilot.press("slash", "escape")
            assert table.has_focus, "Escape returns to the empty list"
            assert empty_text(rig.app) == "Loading installed packages…"
            assert await empty_for(pilot, rig.app, TypeFilter.UPGRADES) == "Loading updates…"
            assert await empty_for(pilot, rig.app, TypeFilter.PINNED) == "Loading pins…"
            assert await empty_for(pilot, rig.app, TypeFilter.AVAILABLE) == AVAILABLE_PROMPT
        finally:
            catalog.gate.set()
        await settle(pilot)
        assert await empty_for(pilot, rig.app, TypeFilter.UPGRADES) == "Everything is up to date."
        assert await empty_for(pilot, rig.app, TypeFilter.INSTALLED) is None, "rows are shown"
        pins = await empty_for(pilot, rig.app, TypeFilter.PINNED)
        assert pins is not None
        assert "Loading" not in pins


async def test_ux_01_a_failed_load_keeps_its_error() -> None:
    world = FakeWorld.generate(10)
    service = PackageService(BrokenCatalog(world), FakeRunner(world), FakeBrokerGateway(world))
    app = WingbayApp(service, demo=True)

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        for kind in (TypeFilter.ALL, TypeFilter.UPGRADES, TypeFilter.INSTALLED):
            text = await empty_for(pilot, app, kind) or ""
            assert text.startswith("Cannot read packages: the WinGet module did not answer")
            assert "Press R (Shift+R) to try again" in text
        assert "unavailable" in (await empty_for(pilot, app, TypeFilter.PINNED) or "")


async def test_ux_01_a_failed_search_keeps_its_error() -> None:
    world = FakeWorld.generate(10)

    class BrokenSearch(FakeCatalog):
        @override
        def search(self, query: str) -> list[Package]:
            msg = "no source answered"
            raise AppError(msg)

    service = PackageService(BrokenSearch(world), FakeRunner(world), FakeBrokerGateway(world))
    app = WingbayApp(service, demo=True)

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("4", "slash", *"contoso", "enter")
        await settle(pilot)
        assert empty_text(app) == "Search failed: no source answered"


async def test_ux_01_not_installed_says_searching_until_results_arrive() -> None:
    world = FakeWorld.generate(10)
    gate = threading.Event()

    class SlowSearch(FakeCatalog):
        @override
        def search(self, query: str) -> list[Package]:
            gate.wait(timeout=5)
            return super().search(query)

    service = PackageService(SlowSearch(world), FakeRunner(world), FakeBrokerGateway(world))
    app = WingbayApp(service, demo=True)

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("4", "slash", *"zzz", "enter")
        try:
            await pilot.pause()
            assert empty_text(app) == "Searching the sources for “zzz”…"
        finally:
            gate.set()
        await settle(pilot)
        assert empty_text(app) == "No package in the sources matches “zzz”."
        assert await empty_for(pilot, app, TypeFilter.ALL) == SEARCH_PROMPT[TypeFilter.ALL], (
            "All keeps its own filter text"
        )


# UX-02


async def test_ux_02_nothing_changes_before_review() -> None:
    rig = Rig()
    before = rig.snapshot()

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a", "u")
        assert rig.snapshot() == before
        assert rig.runner.ran == []
        plan = review.proposal.plan
        table = review.query_one("#plan", DataTable)
        assert table.row_count == len(plan)
        for row, plan_item in enumerate(plan.items):
            cells = [str(c) for c in table.get_row_at(row)]
            assert cells[2] == plan_item.package.name
            assert cells[4] in {"User", "Admin", "Choose"}
            assert cells[5], "every item says why it takes its route"
        assert "Nothing has changed yet" in static_text(rig.app, "#review-notes")
        await pilot.press("escape")
        await settle(pilot)
        assert rig.snapshot() == before


# UX-03


async def test_ux_03_uninstall_asks_first() -> None:
    rig = Rig()
    before = rig.snapshot()

    async with rig.app.run_test(size=SIZE) as pilot:
        await open_review(pilot, "x", "r")
        await pilot.press("enter")
        await pilot.pause()
        dialog = rig.app.screen
        assert isinstance(dialog, ConfirmUninstall)
        assert rig.app.focused is not None
        assert rig.app.focused.id == "no"
        await pilot.press("enter")
        await settle(pilot)
        assert rig.snapshot() == before, "Enter on the focused No keeps the packages"
        assert isinstance(rig.app.screen, ReviewScreen)

        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("escape")
        await settle(pilot)
        assert rig.snapshot() == before, "Escape keeps the packages"

        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("right", "left", "enter")
        await settle(pilot)
        assert rig.snapshot() == before, "moving back to No keeps the packages"

        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("right", "enter")
        await settle(pilot)
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen))
        assert len(rig.world.installed) == len(before) - 1

    cli_world = FakeWorld.generate(10)
    out = io.StringIO()
    cli = Cli(
        PackageService(FakeCatalog(cli_world), FakeRunner(cli_world)), out=out, err=io.StringIO()
    )
    target = next(iter(cli_world.installed))
    args = Parser.build().parse_args(["uninstall", target, "--yes"])
    assert cli.run(args) is ExitCode.NEEDS_CONFIRMATION
    assert target in cli_world.installed


# UX-49


async def test_ux_49_uninstall_lets_the_user_pick_among_installed_versions() -> None:
    world = FakeWorld.generate(40)
    target = world.add_side_by_side()
    newest, middle, oldest = world.side_by_side[target]
    rig = Rig(world=world)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, target)
        await open_review(pilot, "r")
        assert f"{newest}, {middle}, {oldest}" in static_text(rig.app, "#review-notes")
        await pilot.press("enter")
        await wait_for(pilot, lambda: showing(rig.app, ConfirmUninstall))
        versions = rig.app.screen.query_one(VersionList)
        assert rig.app.focused is versions
        assert versions.selected == [], "nothing is chosen for the user"

        await pilot.press("tab", "tab", "enter")
        await pilot.pause()
        assert isinstance(rig.app.screen, ConfirmUninstall), "Yes needs a version"
        assert "at least one version" in static_text(rig.app, "#confirm-error")
        assert rig.runner.ran == []

        await pilot.press("down", "x", "down", "x", "right", "right", "enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        assert len(rig.runner.ran) + rig.gateway.prompts >= 1
        assert world.side_by_side[target] == (newest,)
        assert world.installed[target].package.installed_version == newest
        removed = [(e.from_version, e.to_version) for e in rig.history.entries()]
        assert removed == [(middle, None), (oldest, None)]


async def test_ux_49_escape_keeps_every_version() -> None:
    world = FakeWorld.generate(40)
    target = world.add_side_by_side()
    before = world.side_by_side[target]
    rig = Rig(world=world)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, target)
        await open_review(pilot, "r")
        await pilot.press("enter")
        await wait_for(pilot, lambda: showing(rig.app, ConfirmUninstall))
        await pilot.press("x", "escape")
        await settle(pilot)
        assert isinstance(rig.app.screen, ReviewScreen)
        assert world.side_by_side[target] == before


# UX-04


async def test_ux_04_one_prompt_and_review_count() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a", "u")
        plan = review.proposal.plan
        brokered = [i for i in plan.admin_items if i.package.source == "winget"]
        assert brokered, "the synthetic world has admin items for the broker"
        expected = review.proposal.expected_prompts
        assert f"UAC Prompts: {expected}" in static_text(rig.app, "#review-summary")
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        alone = len(plan.admin_items) - len(brokered)
        assert rig.gateway.prompts == 1
        assert expected == alone + 1


# UX-05


async def test_ux_05_shift_a_selects_pinned_and_unknown_too() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await show_type(pilot, TypeFilter.INSTALLED)
        await pilot.press("A")
        state = grid_state(rig.app)
        visible = state.visible()
        assert any(p.pinned or p.has_unknown_version for p in visible)
        assert all(p.id in state.selection for p in visible), "A selects every shown row"


async def test_ux_05_bulk_selection_skips_pinned_and_unknown() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await show_type(pilot, TypeFilter.INSTALLED)
        await pilot.press("a")
        state = grid_state(rig.app)
        excluded = [p for p in state.visible() if p.pinned or p.has_unknown_version]
        assert excluded, "the synthetic world has pinned and unknown-version packages"
        assert not any(p.id in state.selection for p in excluded)
        table = grid(rig.app)
        states = {str(table.get_cell(p.id, "state")) for p in excluded}
        assert states <= {"Pinned", "Unknown Version"}, "the reason is spelled out"

        await pilot.press("n")
        await highlight(pilot, rig.app, excluded[0].id)
        assert "a skips it" in static_text(rig.app, "#info"), "the package line explains"
        await pilot.press("x")
        assert static_text(rig.app, "#status") == "1 Selected · 0 Queued", "never hidden"
        assert excluded[0].id in state.selection, "one at a time still works"


async def test_ux_05_updates_lists_pinned_packages() -> None:
    rig = Rig()
    pinned = [e.package for e in rig.world.installed.values() if e.package.pinned]
    hidden = {p.id for p in pinned if p.available_version is not None}
    assert hidden, "the synthetic world pins an upgradable one"

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await show_type(pilot, TypeFilter.UPGRADES)
        state = grid_state(rig.app)
        listed = {p.id for p in state.visible() if p.pinned}
        assert hidden <= listed, "WinGet hid them"
        table = grid(rig.app)
        for package_id in listed:
            assert str(table.get_cell(package_id, "state")) == "Pinned"
            assert str(table.get_cell(package_id, "available")), "the update still shows"
        await pilot.press("a")
        assert not any(i in state.selection for i in listed), "select-all leaves pins alone"


async def test_ux_05_blocking_pin_refuses_upgrade() -> None:
    rig = Rig()
    package = next(e.package for e in rig.world.installed.values() if e.package.pinned)
    rig.pins._pins[package.id] = Pin(package.id, PinKind.BLOCKING, package.source)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, package.id)
        await pilot.press("u")
        await settle(pilot)
        assert isinstance(rig.app.screen, MainScreen), "a refused upgrade opens no Review"
        notes = notes_of(rig.app)
        assert any("Blocking" in n and "unpin" in n for n in notes), notes


async def test_ux_05_pinning_pin_allows_an_explicit_upgrade() -> None:
    rig = Rig()
    package = next(
        e.package
        for e in rig.world.installed.values()
        if e.package.pinned and e.package.available_version is not None
    )

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("2", "a")
        assert package.id not in grid_state(rig.app).selection, "A leaves the pin alone"
        await pilot.press("n")
        await highlight(pilot, rig.app, package.id)
        await pilot.press("u")
        await wait_for(pilot, lambda: showing(rig.app, ConfirmPinned))
        await pilot.press("right", "enter")
        review = await open_review(pilot)
        assert [(i.package.id, i.action) for i in review.proposal.plan.items] == [
            (package.id, Action.UPGRADE)
        ]


# UX-06


class GatedRunner(FakeRunner):
    """A runner that holds each item until the test releases it."""

    def __init__(self, world: FakeWorld) -> None:
        super().__init__(world)
        self.started = threading.Event()
        self.release = threading.Event()
        self.killed = False

    @override
    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,
        installer_log: str | None = None,
        cancel: CancelToken | None = None,
    ) -> ItemResult:
        self.started.set()
        deadline = time.monotonic() + 10
        while not self.release.wait(timeout=0.01):
            if cancel is not None and cancel.is_interrupted:
                break
            if time.monotonic() > deadline:
                self.killed = True
                break
        return super().run(item, progress, installer_log, cancel)


async def test_ux_06_cancel_stops_after_current_item() -> None:
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a", "u")
        total = len(review.proposal.plan)
        assert total >= 3
        await pilot.press("enter")
        await wait_for(pilot, runner.started.is_set, then_settle=False)
        assert isinstance(rig.app.screen, RunScreen)
        await pilot.press("c")
        assert "Stopping after the current item" in static_text(rig.app, "#run-status")
        runner.release.set()
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = summary_of(rig.app)
        assert not runner.killed
        assert summary.cancelled
        assert summary.count(ItemStatus.SKIPPED) == total - 1
        assert len(runner.ran) == 1
        await settle(pilot)


async def start_gated_run(pilot: Pilot[int], runner: GatedRunner) -> RunScreen:
    """Run every upgrade; return the Run screen while its first item is held."""
    await open_review(pilot, "a", "u")
    await pilot.press("enter")
    await wait_for(pilot, runner.started.is_set, then_settle=False)
    screen = pilot.app.screen
    assert isinstance(screen, RunScreen)
    return screen


async def test_ux_06_ctrl_c_interrupts_the_run() -> None:
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=SIZE) as pilot:
        await start_gated_run(pilot, runner)
        await pilot.press("ctrl+c")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = summary_of(rig.app)
        assert len(runner.ran) == 1, "nothing else started"
        assert summary.count(ItemStatus.FAILED) == 1
        assert summary.cancelled
        assert rig.app.is_running, "one Ctrl+C does not quit"


async def test_ux_06_ctrl_c_twice_quits_even_during_a_run() -> None:
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=SIZE) as pilot:
        await start_gated_run(pilot, runner)
        await pilot.press("ctrl+c", "ctrl+c")
        await wait_for(pilot, lambda: not rig.app.is_running, then_settle=False)
    assert len(runner.ran) <= 1


class SlowStopRunner(GatedRunner):
    """A runner whose WinGet takes a moment to stop and prints more after Ctrl+C."""

    @override
    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,
        installer_log: str | None = None,
        cancel: CancelToken | None = None,
    ) -> ItemResult:
        assert cancel is not None
        self.started.set()
        assert self.release.wait(timeout=10), "the test never let WinGet stop"
        assert cancel.is_interrupted
        progress(Progress(item.seq, ItemStatus.RUNNING, output="WinGet stopped"))
        return ItemResult(item.seq, ItemStatus.FAILED, message="interrupted")


async def test_ux_06_quitting_mid_run_still_records_how_the_step_ended(tmp_path: Path) -> None:
    world = FakeWorld.generate(40)
    runner = SlowStopRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner, logs=tmp_path)

    async with rig.app.run_test(size=SIZE) as pilot:
        await start_gated_run(pilot, runner)
        await pilot.press("ctrl+c", "ctrl+c")
        await wait_for(pilot, lambda: not rig.app.is_running, then_settle=False)
        runner.release.set()
    await asyncio.to_thread(wait_until, lambda: bool(rig.history.saved))

    (log,) = tmp_path.glob("*-*.log")
    text = log.read_text(encoding="utf-8")
    assert re.search(r"\[1 [^\]]+\] Result: Failed", text)
    assert re.search(r"\[1 [^\]]+\] Detail: interrupted", text)
    assert "stopped early" in text
    assert rig.history.saved[0].message == "interrupted"


async def test_ux_06_ctrl_c_copies_selected_text_first() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("slash", *"atlas")
        rig.app.screen.query_one("#filter", Input).select_all()
        await pilot.press("ctrl+c")
        assert rig.desktop.copied == ["atlas"]
        assert notes_of(rig.app) == []
        await pilot.press("escape", "ctrl+c")
        assert notes_of(rig.app) == ["Press Ctrl+C again to quit."]
        rig.app.action_interrupt()
        await wait_for(pilot, lambda: not rig.app.is_running, then_settle=False)


@pytest.mark.parametrize("key", ["q", "ctrl+q"])
async def test_ux_06_no_single_key_quits(key: str) -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press(key)
        await settle(pilot)
        assert rig.app.is_running
        assert isinstance(rig.app.screen, MainScreen)


async def test_ux_48_shift_r_refreshes_the_list() -> None:
    world = FakeWorld.generate(10)
    rig = Rig(world=world)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        before = grid(rig.app).row_count
        gone = next(iter(world.installed))
        del world.installed[gone]
        await pilot.press("R")
        await settle(pilot)
        assert grid(rig.app).row_count == before - 1


async def test_ux_16_the_log_follows_only_from_the_end() -> None:
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=SIZE) as pilot:
        run = await start_gated_run(pilot, runner)
        log = run.query_one(LiveLog)
        for number in range(60):
            log.add(f"line {number}")
        # New lines show while the log is at its end.
        await wait_for(pilot, lambda: log.max_scroll_y > 0, then_settle=False)
        await wait_for(pilot, lambda: log.is_vertical_scroll_end, then_settle=False)
        log.focus()
        await pilot.press("home")
        await wait_for(pilot, lambda: log.scroll_y == 0, then_settle=False)
        for number in range(20):
            log.add(f"more {number}")
        await pilot.pause()
        assert log.scroll_y == 0 < log.max_scroll_y, "reading back is not disturbed"
        await pilot.press("end")
        await wait_for(pilot, lambda: log.is_vertical_scroll_end, then_settle=False)
        end = log.max_scroll_y
        log.add("last")
        # End follows again.
        await wait_for(pilot, lambda: log.max_scroll_y > end, then_settle=False)
        await wait_for(pilot, lambda: log.is_vertical_scroll_end, then_settle=False)
        runner.release.set()
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)


async def test_ux_16_end_follows_while_lines_keep_coming() -> None:
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=SIZE) as pilot:
        run = await start_gated_run(pilot, runner)
        log = run.query_one(LiveLog)
        for number in range(60):
            log.add(f"line {number}")
        await wait_for(pilot, lambda: log.max_scroll_y > 0, then_settle=False)
        await wait_for(pilot, lambda: log.is_vertical_scroll_end, then_settle=False)
        log.focus()
        await pilot.press("home")
        await wait_for(pilot, lambda: not log.following, then_settle=False)
        # The key's own action: pilot.press would wait until the scroll is over.
        log.action_scroll_end()
        await wait_for(pilot, lambda: log.scroll_y > 0, then_settle=False)
        # Lines that arrive before the log has reached its end are followed too.
        end = log.max_scroll_y
        for number in range(20):
            log.add(f"more {number}")
        await wait_for(pilot, lambda: log.max_scroll_y > end, then_settle=False)
        await wait_for(pilot, lambda: log.scroll_y == log.max_scroll_y, then_settle=False)
        runner.release.set()
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)


async def test_ux_16_the_log_can_be_maximized_and_progress_fills_the_width() -> None:
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=SIZE) as pilot:
        run = await start_gated_run(pilot, runner)
        assert run.query_one("#run-progress Bar").size.width > SIZE[0] * 0.8
        log, items = run.query_one(LiveLog), run.query_one("#run-items")
        height = log.size.height
        await pilot.press("m")
        await pilot.pause()
        assert not items.display
        assert log.has_focus
        assert log.size.height > height * 2
        await pilot.press("escape")
        await pilot.pause()
        assert items.display
        assert items.has_focus
        assert log.size.height == height
        runner.release.set()
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)


# UX-07


async def test_ux_07_failure_continues_and_retry() -> None:
    rig = Rig(broker=BrokerState.NOT_INSTALLED)
    broken = next(i for i in upgradable_ids(rig.world) if "Broken" in i)
    others = [i for i in upgradable_ids(rig.world) if i != broken][:2]

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        state = grid_state(rig.app)
        for package_id in [broken, *others]:
            state.selection.toggle(package_id)
        await pilot.press("u", "enter")
        await settle(pilot)
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = summary_of(rig.app)
        assert [i.package.id for i in summary.failed] == [broken]
        assert summary.count(ItemStatus.SUCCEEDED) == len(others)
        rows = rig.app.screen.query_one("#summary-items", DataTable)
        texts = [str(rows.get_row_at(r)[2]) for r in range(rows.row_count)]
        assert any(t.startswith("Failed:") and "1603" in t for t in texts)

        await pilot.press("r")
        await settle(pilot)
        review = rig.app.screen
        assert isinstance(review, ReviewScreen)
        assert [i.package.id for i in review.proposal.plan.items] == [broken]


class FailingRunner(FakeRunner):
    """Fails each package in ``codes`` with its exit code."""

    def __init__(self, world: FakeWorld, codes: dict[str, int]) -> None:
        super().__init__(world)
        self.codes = codes

    @override
    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,
        installer_log: str | None = None,
        cancel: CancelToken | None = None,
    ) -> ItemResult:
        code = self.codes.get(item.package.id)
        if code is None:
            return super().run(item, progress, installer_log, cancel)
        return ItemResult(item.seq, ItemStatus.FAILED, exit_code=code, message="it failed")


async def test_ux_07_retry_leaves_out_what_cannot_succeed() -> None:
    world = FakeWorld.generate(40)
    denied, other = upgradable_ids(world)[:2]
    runner = FailingRunner(world, {denied: 0x8A150114, other: 1603})
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        for package_id in (denied, other):
            grid_state(rig.app).selection.toggle(package_id)
        await pilot.press("u", "enter")
        await settle(pilot)
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)

        await pilot.press("r")
        await settle(pilot)
        review = rig.app.screen
        assert isinstance(review, ReviewScreen)
        assert [i.package.id for i in review.proposal.plan.items] == [other]
        notes = str(review.query_one("#review-notes", Static).render())
        assert "Not retried:" in notes


async def test_ux_07_retry_stays_when_nothing_can_succeed() -> None:
    world = FakeWorld.generate(40)
    denied = upgradable_ids(world)[0]
    runner = FailingRunner(world, {denied: 0x8A150114})
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        grid_state(rig.app).selection.toggle(denied)
        await pilot.press("u", "enter")
        await settle(pilot)
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        await pilot.press("r")
        await settle(pilot)

        assert isinstance(rig.app.screen, SummaryScreen)


# UX-08


async def test_ux_08_restart_banner() -> None:
    rig = Rig(broker=BrokerState.NOT_INSTALLED)
    restart = next(i for i in upgradable_ids(rig.world) if "Restart" in i)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        grid_state(rig.app).selection.toggle(restart)
        await pilot.press("u", "enter")
        await settle(pilot)
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        banner = rig.app.screen.query_one("#reboot-banner", Static)
        assert banner.display
        assert "Restart Windows" in str(banner.render())


# UX-09


SCREEN_BINDINGS = (MainScreen, ReviewScreen, RunScreen, SummaryScreen, LogScreen)


KEY_NAMES = {"slash": "/", "question_mark": "?", "escape": "escape",
             "enter": "enter"}  # fmt: skip


def help_keys(screen_name: str) -> set[str]:
    """Every key the help screen documents for ``screen_name``, lowercased."""
    keys: set[str] = set()
    for label, _ in KEYS[screen_name]:
        keys.update(part.strip().casefold() for part in label.split("/") if part.strip())
    return keys


@pytest.mark.parametrize("screen", SCREEN_BINDINGS, ids=lambda s: s.__name__)
def test_ux_09_every_action_has_a_key(screen: type[Screen[object]]) -> None:
    documented = help_keys(screen.__name__)
    for binding in screen.BINDINGS:
        assert not isinstance(binding, tuple)
        if binding.action in {"hold", "restore"}:
            continue
        keys = {KEY_NAMES.get(k, k).casefold() for k in binding.key.split(",")}
        in_help = bool(keys & documented)
        assert binding.show or in_help, f"{screen.__name__}: {binding.key} is in neither"
    assert {k for k, _ in GLOBAL} == {"?", "t", "Escape", "Ctrl+C twice"}


async def test_ux_09_help_lists_the_current_screen() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("question_mark")
        await pilot.pause()
        assert isinstance(rig.app.screen, HelpScreen)
        table = rig.app.screen.query_one("#help-keys", DataTable)
        assert table.row_count == len(KEYS["MainScreen"]) + len(GLOBAL)
        await pilot.press("escape")
        assert isinstance(rig.app.screen, MainScreen)


# UX-10


async def test_ux_10_filter_as_you_type() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("slash")
        assert isinstance(rig.app.focused, Input)
        table = grid(rig.app)
        total = table.row_count
        await pilot.press(*"fabrikam")
        await pilot.pause()
        assert 0 < table.row_count < total
        assert all("fabrikam" in i.casefold() for i in column(table, "id"))
        await pilot.press(*"zzz")
        await pilot.pause()
        assert table.row_count == 0
        assert main_screen(rig.app).query_one("#empty", Static).display


# UX-11


HOSTILE = "Contoso\x1b[2J\x07Widget\u202e\r\nNext"


async def test_ux_11_control_characters_stripped() -> None:
    world = FakeWorld.generate(10)
    hostile = package("Contoso.Hostile", name=HOSTILE)
    world.installed[hostile.id] = FakeEntry(hostile, InstallerFacts())
    rig = Rig(world=world)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        name = str(grid(rig.app).get_cell(hostile.id, "name"))
        assert name == DisplayText.cell(HOSTILE)
        assert not any(ord(c) < 0x20 or c in "\x7f\u202e" for c in name)


# UX-12


def test_ux_12_scripted_use_is_safe() -> None:
    world = FakeWorld.generate(20)
    target = next(e.package.id for e in world.installed.values() if e.package.is_upgradable)
    out, err = io.StringIO(), io.StringIO()
    cli = Cli(PackageService(FakeCatalog(world), FakeRunner(world)), out=out, err=err)

    code = cli.run(Parser.build().parse_args(["upgrade", target]))

    assert code is ExitCode.NEEDS_CONFIRMATION
    assert world.installed[target].package.is_upgradable
    assert [int(c) for c in ExitCode] == [0, 1, 2, 3, 4, 130]


# UX-13


NEXT_THEME = {DARK.name: LIGHT.name, LIGHT.name: BLACK.name, BLACK.name: DARK.name}


@pytest.mark.parametrize("theme", list(NEXT_THEME))
async def test_ux_13_every_theme_legible(theme: str) -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        rig.app.theme = theme
        await settle(pilot)
        variables = rig.app.theme_variables
        assert Contrast.ratio(variables["foreground"], variables["background"]) >= 4.5
        assert Contrast.ratio(variables["foreground"], variables["surface"]) >= 4.5
        await pilot.press("t")
        assert rig.app.theme == NEXT_THEME[theme], "T cycles dark, light, black"


async def test_ux_13_a_picked_theme_is_remembered() -> None:
    rig = Rig()
    saved: list[str] = []
    app = WingbayApp(
        rig.service,
        theme_name="light",
        demo=True,
        save_setting=lambda _table, key, value: saved.append(f"{key}={value}"),
    )

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        assert app.theme == LIGHT.name
        assert saved == [], "starting up saves nothing"
        await pilot.press("t", "t")
        assert saved == ["theme=black", "theme=dark"]


async def test_ux_13_a_theme_that_cannot_be_saved_still_applies_and_says_so() -> None:
    rig = Rig()

    def refuse(_table: str, _key: str, _value: str | int) -> None:
        msg = "Cannot save the theme in [config.toml]: access denied"
        raise ConfigurationError(msg)

    app = WingbayApp(rig.service, demo=True, save_setting=refuse, notices=["theme must be one of"])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        assert notes_of(app) == ["theme must be one of"], "a bad saved theme is reported"
        await pilot.press("t")
        assert app.theme == LIGHT.name
        waiting = [problem.message for problem in app.problems]
        assert len(waiting) == 2, "the new problem waits behind the first"
        assert "not saved for next time" in waiting[-1]
        assert "access denied" in waiting[-1]


async def test_ux_13_black_theme_keeps_black_and_separates_its_parts() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        rig.app.theme = BLACK.name
        await settle(pilot)
        variables = rig.app.theme_variables
        assert variables["background"].upper() == "#000000"
        lifted = {n: variables[n].upper() for n in ("surface", "panel", "footer-background")}
        for name, color in lifted.items():
            assert "#0D0D0D" <= color[:7] <= "#161616", f"{name} is {color}, not near-black"
        assert Contrast.ratio(variables["border-blurred"], "#000000") >= 3, "borders show"
        for cursor in ("block-cursor-background", "block-cursor-blurred-background"):
            assert Contrast.ratio(variables[cursor][:7], "#000000") >= 2, f"{cursor} shows"
        table = grid(rig.app)
        assert table.has_focus
        assert table.styles.background.hex == "#000000", "table rows stay pure black"
        assert table.styles.background_tint.a == 0, "focus must not tint the table grey"
        assert table.styles.border_top[1].hex == variables["primary"].upper(), "focus shows"
        await pilot.press("slash")
        assert table.styles.border_top[1].hex == variables["border-blurred"].upper()


class Contrast:
    """WCAG contrast between two ``#rrggbb`` colors."""

    @staticmethod
    def luminance(color: str) -> float:
        rgb = color.lstrip("#")[:6]
        channels = [int(rgb[i : i + 2], 16) / 255 for i in (0, 2, 4)]
        linear = [
            c / 12.92 if c <= 0.03928 else math.pow((c + 0.055) / 1.055, 2.4) for c in channels
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    @classmethod
    def ratio(cls, first: str, second: str) -> float:
        a, b = sorted((cls.luminance(first), cls.luminance(second)), reverse=True)
        return (a + 0.05) / (b + 0.05)


# UX-14


async def test_ux_14_broker_fallback_is_announced() -> None:
    rig = Rig()
    rig.gateway.fail_open = True

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a", "u")
        assert review.proposal.plan.admin_items
        before = rig.snapshot()
        await pilot.press("enter")
        await wait_for(pilot, lambda: showing(rig.app, BrokerDialog), then_settle=False)
        assert "declined" in static_text(rig.app, "#broker-reason")
        assert rig.snapshot() == before, "nothing runs before the answer"
        await pilot.press("escape")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, ReviewScreen))
        assert rig.snapshot() == before, "going back runs nothing"
        await pilot.press("enter")
        await wait_for(pilot, lambda: showing(rig.app, BrokerDialog), then_settle=False)
        await pilot.press("right", "enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = summary_of(rig.app)
        assert summary.results, "the run continued without the broker"
        warning = rig.app.screen.query_one("#summary-warnings", Static)
        assert warning.display
        assert "prompt one by one" in str(warning.render())


async def test_ux_14_a_broker_that_stops_mid_run_asks_and_can_restart() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a", "u")
        admin = [item.seq for item in review.proposal.plan.admin_items]
        assert len(admin) >= 2
        rig.gateway.lose_before = {admin[1]}
        await pilot.press("enter")
        await wait_for(pilot, lambda: showing(rig.app, BrokerLostDialog), then_settle=False)
        reason = static_text(rig.app, "#broker-reason")
        assert "idle timeout" in reason
        assert "had not started" in reason
        await pilot.press("r")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = summary_of(rig.app)
        assert admin[1] in summary.brokered, "it ran through the restarted broker"
        assert rig.gateway.prompts == 2, "one more UAC prompt for the restart"
        assert "Broker restarted" in static_text(rig.app, "#summary-warnings")


async def test_ux_14_escape_on_a_stopped_broker_stops_the_run() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a", "u")
        admin = [item.seq for item in review.proposal.plan.admin_items]
        rig.gateway.lose_before = {admin[0]}
        await pilot.press("enter")
        await wait_for(pilot, lambda: showing(rig.app, BrokerLostDialog), then_settle=False)
        await pilot.press("escape")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = summary_of(rig.app)
        assert summary.results[admin[0]].status is ItemStatus.SKIPPED
        assert "the run was stopped" in static_text(rig.app, "#summary-warnings")


async def test_ux_14_an_outdated_broker_is_never_called_ready() -> None:
    rig = Rig(broker=BrokerState.HASH_MISMATCH)

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a", "u")
        prompts = len(review.proposal.plan.admin_items)
        summary = static_text(rig.app, "#review-summary")
        assert f"UAC Prompts: {prompts} (Broker Outdated)" in summary
        assert "does not match this version" in static_text(rig.app, "#review-warning")
        before = rig.snapshot()
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(rig.app.screen, BrokerDialog)
        assert "wingbay broker install" in static_text(rig.app, "#broker-fix")
        await pilot.press("enter")
        await settle(pilot)
        assert rig.app.screen is review, "Enter goes back"
        assert rig.snapshot() == before
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("right", "enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        assert rig.gateway.prompts == 0, "an outdated broker is not started"
        assert "Broker not used" in static_text(rig.app, "#summary-warnings")


async def test_ux_14_no_warning_when_no_step_needs_the_broker() -> None:
    rig = Rig(broker=BrokerState.HASH_MISMATCH)

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a", "u")
        for row, item in enumerate(review.proposal.plan.items):
            if item.decision.is_admin:
                review.query_one("#plan", DataTable).move_cursor(row=row)
                await pilot.press("u")
        assert not review.proposal.plan.admin_items
        assert not review.query_one("#review-warning").display
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)


async def test_ux_28_routes_can_be_changed_and_reset() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a", "u")
        table = review.query_one("#plan", DataTable)
        items = review.proposal.plan.items
        row = next(i for i, item in enumerate(items) if item.decision.is_admin)
        table.move_cursor(row=row)
        default = items[row].decision
        await pilot.press("a")
        assert "already runs as admin" in notes_of(rig.app)[-1]
        await pilot.press("d")
        assert "already uses its default route" in notes_of(rig.app)[-1]
        await pilot.press("u")
        assert review.proposal.plan.items[row].route is Route.USER
        assert table.cursor_row == row
        await pilot.press("d")
        assert review.proposal.plan.items[row].decision == default
        await pilot.press("u", "a")
        assert review.proposal.plan.items[row].decision == default
        assert not review.proposal.overrides, "back on the default leaves no override"
        fixed = next(
            i
            for i, item in enumerate(items)
            if not item.decision.is_admin and not item.decision.is_unknown
        )
        table.move_cursor(row=fixed)
        await pilot.press("a")
        assert "can only run as user" in notes_of(rig.app)[-1]


async def test_ux_29_the_default_type_is_used_and_saved() -> None:
    rig = Rig()
    saved: list[tuple[str, str]] = []
    app = WingbayApp(
        rig.service,
        demo=True,
        default_type="upgrades",
        save_setting=lambda _table, key, value: saved.append((key, str(value))),
    )

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        assert grid_state(app).type is TypeFilter.UPGRADES
        await pilot.press("4")
        await pilot.press("s")
        assert saved == [], "switching types saves nothing, and s is not a shortcut"
        await pilot.press("comma")
        await pilot.pause()
        await highlight_setting(pilot, app, labels.SETTING_START)
        assert settings_rows(app)[labels.SETTING_START] == "Upgrades"
        await pilot.press("right")
        await pilot.pause()
        assert settings_rows(app)[labels.SETTING_START] == "Pinned"
        assert saved == [("default_type", "pinned")]


async def test_ux_14_missing_broker_is_announced_before_the_run() -> None:
    rig = Rig(broker=BrokerState.NOT_INSTALLED)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await open_review(pilot, "a", "u")
        assert "(No Broker)" in static_text(rig.app, "#review-summary")


# UX-15


def test_ux_15_demo_changes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        msg = "demo mode started a process"
        raise AssertionError(msg)

    monkeypatch.setattr("subprocess.Popen", refuse)
    monkeypatch.setattr("subprocess.run", refuse)

    assert Application.main(["--demo", "upgrade", "--all", "--yes"]) in {
        ExitCode.OK,
        ExitCode.ITEMS_FAILED,
    }


async def test_ux_15_demo_is_labelled() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        assert "nothing changes" in rig.app.sub_title


# UX-16


class WordyRunner(GatedRunner):
    """A runner whose result has a longer reason than a table cell shows."""

    REASON = "close relay.exe first; " + "it runs from the package folder, " * 5 + "and that is all"

    @override
    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,
        installer_log: str | None = None,
        cancel: CancelToken | None = None,
    ) -> ItemResult:
        super().run(item, progress, installer_log, cancel)
        return ItemResult(item.seq, ItemStatus.SKIPPED, message=self.REASON)


async def test_ux_16_the_log_file_can_be_reached_during_a_run(tmp_path: Path) -> None:
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner, logs=tmp_path)

    async with rig.app.run_test(size=SIZE) as pilot:
        run = await start_gated_run(pilot, runner)
        (path,) = tmp_path.glob("*-*[0-9].log")
        log = run.query_one(LiveLog)
        await wait_for(pilot, lambda: bool(log.border_subtitle), then_settle=False)
        assert str(log.border_subtitle) == str(path)
        assert "Command: winget upgrade" in path.read_text(encoding="utf-8"), "written as it runs"
        await pilot.press("p", "o")
        assert rig.desktop.copied == [str(path)]
        assert rig.desktop.opened == [str(path)]
        runner.release.set()
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)


async def test_ux_16_a_run_without_a_log_file_says_so() -> None:
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=SIZE) as pilot:
        await start_gated_run(pilot, runner)
        await pilot.press("p", "o")
        assert (rig.desktop.copied, rig.desktop.opened) == ([], [])
        runner.release.set()
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)


async def test_ux_16_the_log_shows_the_whole_reason() -> None:
    world = FakeWorld.generate(40)
    runner = WordyRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=SIZE) as pilot:
        await start_gated_run(pilot, runner)
        runner.release.set()
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        lines = summary_of(rig.app).transcript
        assert any(line.endswith(f"Skipped: {WordyRunner.REASON}") for line in lines)


async def test_ux_16_run_logs_are_visible_during_and_after(tmp_path: Path) -> None:
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner, logs=tmp_path)
    broken = next(i for i in upgradable_ids(rig.world) if "Broken" in i)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        grid_state(rig.app).selection.toggle(broken)
        await pilot.press("u", "enter")
        await settle(pilot)
        await pilot.press("enter")
        await wait_for(pilot, runner.started.is_set, then_settle=False)
        assert isinstance(rig.app.screen, RunScreen)
        assert rig.app.screen.query_one("#run-log").display, "the run log shows by default"
        runner.release.set()
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = summary_of(rig.app)
        assert summary.log_path is not None
        assert "Log:" in static_text(rig.app, "#summary-hint")
        assert rig.app.screen.query_one("#summary-log").display, "the run log stays visible"
        assert summary.transcript, "the summary keeps every line the run showed"
        name = summary.plan.items[0].package.name
        assert all(
            re.match(rf"\d\d:\d\d:\d\d \[{re.escape(name)}\] ", line) for line in summary.transcript
        ), "every line names its package"

        await pilot.press("enter")
        await pilot.pause()
        log = rig.app.screen
        assert isinstance(log, LogScreen)
        text = "\n".join(log.lines())
        assert "1603" in text
        assert "Meaning:" in text
        assert "WinGet log file:" in text
        assert "--- WinGet Log ---" in text
        assert static_text(rig.app, "#log-command").startswith("$ winget upgrade --exact --id")

        await pilot.press("o")
        assert rig.desktop.opened == [summary.log_path]
        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(rig.app.screen, SummaryScreen)

        await pilot.press("o")
        assert rig.desktop.opened == [summary.log_path, summary.log_path]


# UX-17


async def test_ux_17_winget_command_can_be_copied_everywhere() -> None:
    rig = Rig(broker=BrokerState.NOT_INSTALLED)
    target = unpinned_upgrade(rig)
    current = next(
        i
        for i, e in rig.world.installed.items()
        if e.package.source is not None and not e.package.is_upgradable and not e.package.pinned
    )

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, current)
        await pilot.press("c")
        assert rig.desktop.copied[-1].startswith(f"winget uninstall --exact --id {current}")
        await highlight(pilot, rig.app, target)
        await pilot.press("c")
        assert rig.desktop.copied[-1].startswith(f"winget upgrade --exact --id {target}")

        review = await open_review(pilot, "u")
        assert static_text(rig.app, "#review-command").startswith("WinGet Command:")
        await pilot.press("c")
        item = review.proposal.plan.items[0]
        assert rig.desktop.copied[-1].startswith(f"winget upgrade --exact --id {item.package.id}")

        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        await pilot.press("c")
        assert rig.desktop.copied[-1].startswith(f"winget upgrade --exact --id {item.package.id}")


# UX-18


async def test_ux_18_admin_column_loads_in_the_background() -> None:
    world = FakeWorld.generate(40)
    gate = threading.Event()

    class SlowFacts(FakeCatalog):
        @override
        def facts(self, action: Action, packages: Sequence[Package]) -> dict[str, InstallerFacts]:
            gate.wait(timeout=5)
            return super().facts(action, packages)

    service = PackageService(SlowFacts(world), FakeRunner(world), FakeBrokerGateway(world))
    app = WingbayApp(service, demo=True, desktop=RecordingDesktop())

    async with app.run_test(size=SIZE) as pilot:
        table = app.screen.query_one("#grid", DataTable)
        await wait_for(pilot, lambda: table.row_count > 0, then_settle=False)
        assert set(column(table, "admin")) == {"…"}, "the grid shows before installer details"

        gate.set()
        await settle(pilot)
        cells = set(column(table, "admin"))
        assert cells <= {"Admin", "User", "May Prompt", "Unknown"}
        assert "Admin" in cells
        assert "User" in cells


# UX-19


async def test_ux_19_tab_and_shift_tab_switch_types() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        screen = main_screen(rig.app)
        bar = screen.query_one("#types", Static)
        assert screen.state.type is TypeFilter.INSTALLED, "the grid opens on Installed"

        seen: list[TypeFilter] = []
        for _ in TypeFilter:
            await pilot.press("tab")
            await pilot.pause()
            seen.append(screen.state.type)
            assert f"{seen[-1].key} {seen[-1].label}" in str(bar.render())
            assert rig.app.focused is grid(rig.app)
        assert seen == [*list(TypeFilter)[1:], TypeFilter.INSTALLED], "Tab wraps after All"

        await pilot.press("shift+tab")
        await pilot.pause()
        assert screen.state.type is TypeFilter.ALL
        await pilot.press("shift+tab", "shift+tab")
        await pilot.pause()
        assert screen.state.type is TypeFilter.PINNED
        assert all(p.pinned for p in screen.state.visible())

        await pilot.press("slash")
        assert isinstance(rig.app.focused, Input), "/ still focuses the filter"
        await pilot.press("shift+tab")
        await pilot.pause()
        assert screen.state.type is TypeFilter.UPGRADES
        assert rig.app.focused is grid(rig.app)
        assert all(p.is_upgradable for p in screen.state.visible())
        await pilot.press("1")
        await pilot.pause()
        assert screen.state.type is TypeFilter.INSTALLED, "number keys pick a type"


async def test_ux_19_left_and_right_switch_types_from_the_grid_only() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        state = grid_state(rig.app)
        await pilot.press("right")
        assert state.type is TypeFilter.UPGRADES
        await pilot.press("left", "left")
        assert state.type is TypeFilter.ALL, "Left wraps, as Shift+Tab does"

        await pilot.press("slash", "a", "c", "left", "b")
        assert rig.app.screen.query_one("#filter", Input).value == "abc", "the text cursor moves"
        assert state.type is TypeFilter.ALL


async def test_ux_19_j_and_k_move_the_row_but_type_in_the_filter() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        table = grid(rig.app)
        await pilot.press("j", "j", "k")
        assert table.cursor_row == 1
        await pilot.press("k", "k")
        assert table.cursor_row == 0, "the top row stops K"
        await pilot.press("slash", "j", "k")
        assert rig.app.screen.query_one("#filter", Input).value == "jk"


async def test_ux_19_g_and_shift_g_go_to_the_ends_but_type_in_the_filter() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        table = grid(rig.app)
        await pilot.press("G")
        assert table.cursor_row == table.row_count - 1
        await pilot.press("g")
        assert table.cursor_row == 0, "one g is enough"
        await pilot.press("slash", "g", "G")
        assert rig.app.screen.query_one("#filter", Input).value == "gG"


async def test_ux_19_escape_on_the_list_clears_the_filter_and_keeps_the_row() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        table = grid(rig.app)
        everything = table.row_count
        await pilot.press("slash", *"contoso", "escape")
        await settle(pilot)
        assert table.has_focus, "the first Escape leaves the filter box"
        shown = table.row_count
        assert 1 < shown < everything
        await pilot.press("down")
        package = main_screen(rig.app)._highlighted()
        assert package is not None
        await pilot.press("escape")
        await settle(pilot)
        box = rig.app.screen.query_one("#filter", Input)
        assert box.value == "", "Escape on the list clears the filter"
        assert table.has_focus
        assert table.row_count == everything
        highlighted = main_screen(rig.app)._highlighted()
        assert highlighted is not None
        assert highlighted.id == package.id, "the cursor stays on the same package"
        await pilot.press("escape")
        await settle(pilot)
        assert isinstance(rig.app.screen, MainScreen), "Escape with no filter does nothing"
        assert table.row_count == everything


async def test_ux_19_a_narrow_bar_drops_counts_not_types() -> None:
    rig = Rig()

    async with rig.app.run_test(size=(80, 24)) as pilot:
        await settle(pilot)
        bar = rig.app.screen.query_one("#types", Static)
        assert str(bar.render()) == " 1 Installed  2 Upgrades  3 Pinned  4 Available  5 All "
        assert bar.render_line(0).text.rstrip().endswith("5 All"), "nothing is cut"
        await pilot.resize_terminal(86, 24)
        await settle(pilot)
        assert str(bar.render()).startswith(" 1 Installed (40)  2 Upgrades  3 Pinned "), "one count"
        await pilot.resize_terminal(160, 48)
        await settle(pilot)
        assert "2 Upgrades (" in str(bar.render()), "the counts return with the room"


# UX-20


def unpinned_upgrade(rig: Rig) -> str:
    return next(
        i
        for i, e in rig.world.installed.items()
        if e.package.is_upgradable and not e.package.pinned and "Broken" not in i
    )


async def run_queue(pilot: Pilot[int], app: WingbayApp) -> RunSummary:
    """Enter opens Review for the queue, Enter runs it; return the summary."""
    await settle(pilot)
    await pilot.press("enter")
    await settle(pilot)
    assert isinstance(app.screen, ReviewScreen), f"expected Review, got {app.screen}"
    await pilot.press("enter")
    await wait_for(pilot, lambda: isinstance(app.screen, SummaryScreen), timeout=10)
    return summary_of(app)


async def test_ux_20_pin_with_a_range_then_unpin() -> None:
    rig = Rig()
    target = unpinned_upgrade(rig)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, target)
        await pilot.press("P")
        await pilot.pause()
        assert isinstance(rig.app.screen, PinDialog)
        meanings = static_text(rig.app, "#pin-meanings").splitlines()
        assert meanings == [kind.meaning for kind in PinKind], "every kind says what it does"
        await pilot.press("3")
        await pilot.pause()
        assert isinstance(rig.app.focused, Input), "Gating asks for a range"
        await pilot.press("1", ".", "*", "*", "enter")
        await pilot.pause()
        assert isinstance(rig.app.screen, PinDialog), "an invalid range keeps the dialog open"
        assert "1.2.*" in static_text(rig.app, "#pin-error")
        await pilot.press("backspace", "enter")
        await settle(pilot)

        assert not isinstance(rig.app.screen, PinDialog)
        assert target not in {pin.package_id for pin in rig.pins.pins()}, "a pin is queued"
        assert str(grid(rig.app).get_cell(target, "queue")) == "Pin"
        summary = await run_queue(pilot, rig.app)
        assert [(r.step, r.detail) for r in summary.pin_results] == [(Step.PIN, "Gating 1.*")]
        pins = {pin.package_id: pin for pin in rig.pins.pins()}
        assert pins[target].kind is PinKind.GATING
        assert pins[target].version == "1.*"
        await pilot.press("escape")
        await settle(pilot)
        table = grid(rig.app)
        assert str(table.get_cell(target, "state")) == "Pinned", "the grid shows the new pin"

        await show_type(pilot, TypeFilter.PINNED)
        assert target in column(table, "id")
        await highlight(pilot, rig.app, target)
        assert "Gating 1.*" in static_text(rig.app, "#info"), "the kind and range show"
        await pilot.press("P")
        await pilot.pause()
        dialog = rig.app.screen
        assert isinstance(dialog, PinDialog)
        assert dialog.kind() is None, "P on a pinned row starts on Unpin"
        assert "Gating (Current)" in str(list(dialog.query(RadioButton))[3].label)
        await pilot.press("enter")
        await pilot.pause()
        assert str(table.get_cell(target, "queue")) == "Unpin"
        await run_queue(pilot, rig.app)
        assert target not in {pin.package_id for pin in rig.pins.pins()}


async def test_ux_20_bulk_pin_reports_each_failure() -> None:
    rig = Rig()
    broken = next(i for i in rig.world.installed if "Broken" in i)
    fine = next(
        i for i, e in rig.world.installed.items() if not e.package.pinned and "Broken" not in i
    )

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        selection = grid_state(rig.app).selection
        selection.toggle(broken)
        selection.toggle(fine)
        await pilot.press("P")
        await pilot.pause()
        dialog = rig.app.screen
        assert isinstance(dialog, PinDialog)
        assert "Pin 2 Packages" in static_text(rig.app, "#pin-banner")
        await pilot.press("2", "enter")  # Blocking
        await settle(pilot)
        assert len(grid_state(rig.app).selection) == 0, "queueing clears the selection"

        summary = await run_queue(pilot, rig.app)
        pins = {pin.package_id: pin for pin in rig.pins.pins()}
        assert pins[fine].kind is PinKind.BLOCKING
        assert broken not in pins
        results = {r.package.id: r for r in summary.pin_results}
        assert results[broken].status is ItemStatus.FAILED
        assert "Simulated pin failure" in results[broken].message
        rows = rig.app.screen.query_one("#summary-items", DataTable)
        texts = [str(rows.get_row_at(r)[2]) for r in range(rows.row_count)]
        assert any(t.startswith("Failed:") and "pin failure" in t for t in texts)


async def test_ux_20_escape_pins_nothing() -> None:
    rig = Rig()
    target = unpinned_upgrade(rig)
    before = rig.pins.pins()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, target)
        await pilot.press("P", "escape")
        await settle(pilot)

        assert rig.pins.pins() == before
        assert len(grid_state(rig.app).queue) == 0


# UX-21


def assert_columns_fit(table: FitTable, keys: Sequence[str]) -> None:
    """Every value in ``keys`` fits its column, and the columns span the table."""
    for key in keys:
        column = table.columns[ColumnKey(key)]
        widest = max((cell_len(str(v)) for v in table.get_column(key)), default=0)
        assert not column.auto_width
        assert column.width >= widest, f"{key} is {column.width} wide, needs {widest}"
    used = sum(column.get_render_width(table) for column in table.columns.values())
    scrollbar = table.styles.scrollbar_size_vertical
    assert table.size.width - scrollbar <= used <= table.size.width, "the table spans its width"


@pytest.mark.parametrize("width", [120, 200])
async def test_ux_21_run_columns_fit_status_and_detail(width: int) -> None:
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=(width, 36)) as pilot:
        await open_review(pilot, "a", "u")
        await pilot.press("enter")
        await wait_for(pilot, runner.started.is_set, then_settle=False)
        await pilot.pause()
        table = rig.app.screen.query_one("#run-items", FitTable)
        assert "Running…" in [str(v) for v in table.get_column("status")]
        assert_columns_fit(table, ["seq", "action", "route", "status", "detail"])
        runner.release.set()
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = rig.app.screen.query_one("#summary-items", FitTable)
        assert_columns_fit(summary, ["package", "action", "result"])


async def test_ux_43_a_long_step_says_what_it_is_doing_and_for_how_long(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_screen, "SHOW_TIME_AFTER", 0.0)
    monkeypatch.setattr(run_screen, "TICK_SECONDS", 0.02)
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=(120, 36)) as pilot:
        await open_review(pilot, "a", "u")
        await pilot.press("enter")
        await wait_for(pilot, runner.started.is_set, then_settle=False)
        screen = rig.app.screen
        assert isinstance(screen, RunScreen)
        seq = screen.proposal.plan.items[0].seq
        words = "Installer checking which files are in use"
        screen._progress(Progress(seq, ItemStatus.RUNNING, words))
        table = screen.query_one("#run-items", FitTable)
        await wait_for(
            pilot,
            lambda: f"{words} · 0s" in [str(v) for v in table.get_column("detail")],
            then_settle=False,
        )
        runner.release.set()
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)


async def test_ux_21_list_columns_fit_and_refit_on_resize() -> None:
    rig = Rig()

    async with rig.app.run_test(size=(120, 36)) as pilot:
        await settle(pilot)
        table = main_screen(rig.app).query_one("#grid", FitTable)
        short = ["mark", "state", "installed", "available", "source", "admin"]
        assert_columns_fit(table, short)
        name_at_120 = table.columns[ColumnKey("name")].width
        await pilot.resize_terminal(200, 36)
        await settle(pilot)
        assert_columns_fit(table, [*short, "name", "id"])
        assert table.columns[ColumnKey("name")].width > name_at_120, "Name takes the new room"
        review = await open_review(pilot, "a", "u")
        assert_columns_fit(review.query_one("#plan", FitTable), ["seq", "action", "route"])


# UX-22


HEADINGS = ("#help-title", "#help-legend-title", "#help-pins-title", "#pin-banner",
            "#help-types-title", "#status",
            "#confirm-banner", "#review-summary", "#summary-headline", "#run-status",
            "#types")  # fmt: skip


def widget_labels(widget: Widget) -> dict[str, str]:
    """The labels one widget shows: button, column header, and border title."""
    where = f"{type(widget).__name__}#{widget.id}"
    found: dict[str, str] = {}
    if isinstance(widget, (Button, RadioButton)):
        found[where] = str(widget.label)
    elif isinstance(widget, DataTable) and widget.show_header:
        for key, column in widget.columns.items():
            found[f"{where} column {key.value}"] = column.label.plain
    if widget.border_title is not None:
        found[f"{where} border"] = str(widget.border_title)
    return found


# Columns whose cells hold status values Wingbay defines; Result is checked up to its colon.
STATUS_COLUMNS = ("state", "queue", "admin", "action", "route", "status", "result")


def status_cells(table: DataTable[str]) -> dict[str, str]:
    """The status values one table shows, by where they are."""
    found: dict[str, str] = {}
    keys = {str(key.value) for key in table.columns}
    for key in STATUS_COLUMNS:
        if key not in keys:
            continue
        for row, value in enumerate(table.get_column(key)):
            text = str(value).split(":", maxsplit=1)[0] if key == "result" else str(value)
            found[f"{type(table).__name__}#{table.id} {key}[{row}]"] = text
    return found


def label_problems(app: WingbayApp) -> dict[str, list[str]]:
    """Labels on the current screen that are not Title Case, by where they are."""
    screen = app.screen
    found: dict[str, str] = {}
    for name, active in screen.active_bindings.items():
        # Only keys Wingbay's classes declare; Textual's built-in keys keep its wording.
        owner = type(active.node)
        ours = owner.__module__.startswith("wingbay")
        if ours and active.binding in vars(owner).get("BINDINGS", []):
            found[f"key {name}"] = active.binding.description
    for widget in screen.query("*"):
        found.update(widget_labels(widget))
    for table in screen.query(DataTable):
        found.update(status_cells(table))
    for selector in HEADINGS:
        for heading in screen.query(selector):
            if heading.display and isinstance(heading, Static):
                found[selector] = str(heading.render())
    return {where: p for where, text in found.items() if (p := TitleCase.problems(text))}


async def test_ux_22_labels_are_title_case_on_every_screen() -> None:
    rig = Rig(broker=BrokerState.NOT_INSTALLED)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        seen: list[str] = []

        async def check(*keys: str) -> None:
            await pilot.press(*keys)
            await settle(pilot)
            seen.append(type(rig.app.screen).__name__)
            assert label_problems(rig.app) == {}, f"after {keys} on {seen}"

        for kind in "12345":
            await check(kind)
        await check("5", "slash", *"atlas", "enter")
        await pilot.press("slash", *("backspace",) * 5, "escape")
        await check("question_mark")
        await check("escape", "escape", "1", "d")
        await check("escape", "P")
        await check("escape")
        await check("3", "P")
        await check("enter", "down", "P")
        await check("enter")
        await check("1", "x", "r", "2", "a", "u")
        await check("enter")
        await check("enter")
        await pilot.press("right", "enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        await check()
        assert {"HelpScreen", "PinDialog", "ReviewScreen"} <= set(seen)
        assert {"ConfirmUninstall", "SummaryScreen"} <= set(seen)


# UX-23


async def test_ux_23_down_from_the_filter_moves_into_the_grid() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        table = grid(rig.app)
        await pilot.press("slash", *"contoso")
        await pilot.pause()
        assert isinstance(rig.app.focused, Input)
        await pilot.press("down")
        assert rig.app.focused is table
        assert table.cursor_row == 0, "from a fresh filter, Down lands on the first row"
        await pilot.press("down", "slash", "down")
        assert rig.app.focused is table
        assert table.cursor_row == 2, "Down from the filter moves one row on"
        await pilot.press("slash", "up")
        assert rig.app.focused is table
        assert table.cursor_row == 1, "Up from the filter moves one row back"


async def test_ux_23_up_from_the_filter_moves_into_the_grid() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        table = grid(rig.app)
        await pilot.press("slash", "up")
        assert rig.app.focused is table
        assert table.cursor_row == 0


# UX-24


def up_to_date(rig: Rig) -> str:
    return next(
        i
        for i, e in rig.world.installed.items()
        if not e.package.is_upgradable
        and not e.package.pinned
        and not e.package.has_unknown_version
        and e.package.source is not None
    )


def popups_of(app: WingbayApp) -> list[str]:
    return [n.message for n in app._notifications]


def said_on(app: WingbayApp) -> list[str]:
    """Every message the current screen's message line showed, oldest first."""
    return [text for line in app.screen.query(MessageLine) for text in line.said]


def notes_of(app: WingbayApp) -> list[str]:
    """Popups, then the current screen's messages."""
    return [*popups_of(app), *said_on(app)]


async def test_ux_24_each_key_queues_on_the_rows_it_fits() -> None:
    rig = Rig()
    current, newer = up_to_date(rig), unpinned_upgrade(rig)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        state = grid_state(rig.app)
        state.selection.toggle(current)
        state.selection.toggle(newer)
        await pilot.press("u")
        await settle(pilot)
        assert isinstance(rig.app.screen, MainScreen), "queueing opens nothing"
        assert state.queue.steps(newer) == (Step.UPGRADE,)
        assert state.queue.steps(current) == ()
        assert any("Skips 1 of 2 selected" in n and "(up to date)" in n for n in notes_of(rig.app))

        state.selection.toggle(current)
        state.selection.toggle(newer)
        await pilot.press("r")
        await settle(pilot)
        assert state.queue.steps(current) == (Step.UNINSTALL,)
        assert state.queue.steps(newer) == (Step.UNINSTALL,), "the newest action wins"
        assert any("replaced an earlier step for 1 package." in n for n in notes_of(rig.app))

        await highlight(pilot, rig.app, current)
        await pilot.press("i")
        await settle(pilot)
        assert any("Nothing to install" in n and "(already installed)" in n
                   for n in notes_of(rig.app))  # fmt: skip
        await pilot.press("r")
        assert state.queue.steps(current) == (), "every target had it, so the key dequeues"


async def test_ux_24_a_key_on_a_batch_dequeues_only_when_all_have_it() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        state = grid_state(rig.app)
        await show_type(pilot, TypeFilter.UPGRADES)
        first = next(p.id for p in state.visible() if not p.pinned)
        await highlight(pilot, rig.app, first)
        await pilot.press("u", "a")
        chosen = [p.id for p in state.selected()]
        assert first in chosen
        assert len(chosen) > 1
        await pilot.press("u")
        await settle(pilot)

        assert all(state.queue.steps(i) == (Step.UPGRADE,) for i in chosen)
        assert f"Queued Upgrade for {len(chosen)} packages." in notes_of(rig.app)

        state.selection.select_all(state.visible())
        await pilot.press("u")
        await settle(pilot)
        assert len(state.queue) == 0, "all had it, so the same key dequeues"
        assert f"Dequeued Upgrade for {len(chosen)} packages." in notes_of(rig.app)


async def test_ux_24_pin_dialog_names_rows_it_skips() -> None:
    rig = Rig()
    missing = next(
        i
        for i in rig.world.catalog
        if i not in rig.world.installed and i not in rig.world.stale_pins
    )
    current = up_to_date(rig)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("5", "slash", *missing, "enter")
        await settle(pilot)
        selection = grid_state(rig.app).selection
        selection.toggle(missing)
        selection.toggle(current)
        await pilot.press("P")
        await pilot.pause()
        assert isinstance(rig.app.screen, PinDialog)
        assert "Pin 1 Package" in static_text(rig.app, "#pin-banner")
        assert "(not installed)" in static_text(rig.app, "#pin-note")


# UX-25


async def test_ux_25_search_rows_come_from_the_filter() -> None:
    rig = Rig()
    missing = next(
        i
        for i in rig.world.catalog
        if i not in rig.world.installed and i not in rig.world.stale_pins
    )

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        screen = main_screen(rig.app)
        screen.search_delay = 0.05
        state = screen.state
        await show_type(pilot, TypeFilter.AVAILABLE)
        assert empty_text(rig.app) == AVAILABLE_PROMPT
        await pilot.press("slash", *missing)
        await wait_for(pilot, lambda: missing in column(grid(rig.app), "id"))
        assert str(grid(rig.app).get_cell(missing, "state")) == "Available"
        assert state.latest_query == missing, "the search ran once typing paused"
        installed_ids = {i.casefold() for i in rig.world.installed}
        assert not {i.casefold() for i in column(grid(rig.app), "id")} & installed_ids

        await pilot.press(*("backspace",) * len(missing))
        await settle(pilot)
        assert grid(rig.app).row_count == 0, "an empty filter lists no search rows"
        assert empty_text(rig.app) == AVAILABLE_PROMPT

        await highlight_search(pilot, rig.app, missing)
        review = await open_review(pilot, "i")
        assert [(i.package.id, i.action) for i in review.proposal.plan.items] == [
            (missing, Action.INSTALL)
        ]


async def highlight_search(pilot: Pilot[int], app: WingbayApp, package_id: str) -> None:
    """Search for ``package_id`` with Enter, then highlight its row."""
    screen = main_screen(app)
    screen.search_delay = 60
    await pilot.press("escape", "5", "slash", *package_id, "enter")
    await settle(pilot)
    assert app.focused is grid(app), "Enter searches and moves to the grid"
    await highlight(pilot, app, package_id)


# UX-26


def installed_pinned_upgrade(rig: Rig) -> str:
    return next(
        i
        for i, e in rig.world.installed.items()
        if e.package.pinned and e.package.available_version is not None and "Broken" not in i
    )


def not_installed(rig: Rig) -> str:
    return next(
        i
        for i, e in rig.world.catalog.items()
        if i not in rig.world.installed
        and i not in rig.world.stale_pins
        and e.package.source == "winget"
        and "Broken" not in i
    )


async def test_ux_26_keys_queue_changes_and_enter_reviews_them_in_run_order() -> None:
    rig = Rig(broker=BrokerState.NOT_INSTALLED)
    newer, current = unpinned_upgrade(rig), up_to_date(rig)
    held, missing = installed_pinned_upgrade(rig), not_installed(rig)
    rig.pins._pins[held] = Pin(held, PinKind.BLOCKING, "winget")

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("enter")
        assert isinstance(rig.app.screen, MainScreen), "an empty queue opens nothing"
        assert any("Nothing is queued" in n for n in notes_of(rig.app))
        state = grid_state(rig.app)
        for package_id, keys in (
            (newer, ("u",)),
            (current, ("r",)),
            (held, ("u", "p", "u")),
        ):
            await highlight(pilot, rig.app, package_id)
            await pilot.press(*keys)
        assert any("Blocking pin; queue an unpin (p) first" in n for n in notes_of(rig.app))
        await highlight_search(pilot, rig.app, missing)
        await pilot.press("i", "p")
        await settle(pilot)
        table = grid(rig.app)
        assert str(table.get_cell(missing, "queue")) == "Install, Pin"
        await pilot.press("escape", "slash", *("backspace",) * len(missing), "escape")
        await settle(pilot)
        assert {newer, current, held, missing} == set(column(table, "id")), "All lists the queue"
        assert empty_text(rig.app) == f"{ALL_PROMPT} Only queued packages show until then."
        assert str(table.get_cell(held, "queue")) == "Unpin, Upgrade"
        assert static_text(rig.app, "#status") == "0 Selected · 6 Queued"

        review = await open_review(pilot)
        rows = review.query_one("#plan", DataTable)
        actions = [str(rows.get_row_at(r)[1]) for r in range(rows.row_count)]
        assert actions == ["Unpin", "Uninstall", "Install", "Upgrade", "Upgrade", "Pin"]
        assert "unpins, uninstalls, installs, upgrades, then pins" in static_text(
            rig.app, "#review-notes"
        )
        await pilot.press("escape")
        await settle(pilot)
        assert isinstance(rig.app.screen, MainScreen)
        assert len(state.queue) == 6, "Escape from Review keeps the queue"

        await highlight(pilot, rig.app, current)
        await pilot.press("z")
        assert len(state.queue) == 5, "z dequeues the highlighted row"
        assert current in column(table, "id"), "and it stays in All until the user moves on"
        summary = await run_queue(pilot, rig.app)
        assert [(r.step, r.status) for r in summary.pin_results] == [
            (Step.UNPIN, ItemStatus.SUCCEEDED),
            (Step.PIN, ItemStatus.SUCCEEDED),
        ]
        assert summary.count(ItemStatus.SUCCEEDED) == 5
        assert len(state.queue) == 0, "a run empties the queue"
        assert current in rig.world.installed


@pytest.mark.parametrize(
    ("leave", "back"),
    [("4", "5"), ("question_mark", "escape"), ("enter", "escape"), ("slash,z", "backspace")],
    ids=["type", "help", "review", "filter"],
)
async def test_ux_26_a_dequeued_row_stays_until_the_user_moves_on(leave: str, back: str) -> None:
    rig = Rig()
    newer, other = unpinned_upgrade(rig), up_to_date(rig)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        for package_id, key in ((newer, "u"), (other, "r")):
            await highlight(pilot, rig.app, package_id)
            await pilot.press(key)
        await show_type(pilot, TypeFilter.ALL)
        table = grid(rig.app)
        await highlight(pilot, rig.app, newer)
        await pilot.press("z")
        assert newer in column(table, "id"), "dequeued, but still listed"
        await pilot.press("d", "escape")
        await settle(pilot)
        await pilot.press("u")
        assert str(table.get_cell(newer, "queue")) == "Upgrade", "so it can be queued again"
        await pilot.press("u")
        assert newer in column(table, "id")

        await pilot.press(*leave.split(","))
        await settle(pilot)
        await pilot.press(back)
        await settle(pilot)
        assert column(table, "id") == [other], "gone after leaving; the queued row stays"


# UX-27


class CountingDetails(FakeCatalog):
    """A catalog that counts description reads."""

    def __init__(self, world: FakeWorld) -> None:
        super().__init__(world)
        self.asked: list[str] = []

    @override
    def details(self, package: Package) -> PackageDetails:
        self.asked.append(package.id)
        return super().details(package)


async def test_ux_27_details_describe_the_highlighted_package() -> None:
    rig = Rig()
    catalog = CountingDetails(rig.world)
    rig.app = WingbayApp(
        PackageService(catalog, rig.runner, rig.gateway, pin_store=rig.pins), demo=True
    )
    first, second = unpinned_upgrade(rig), up_to_date(rig)
    local = next(i for i, e in rig.world.installed.items() if e.package.source is None)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        screen = main_screen(rig.app)
        # The cursor never rests during the sweep, however slow the runner is.
        screen.detail_delay = 60
        catalog.asked.clear()
        for package_id in (second, local, first):
            await highlight(pilot, rig.app, package_id)
        await settle(pilot)
        assert catalog.asked == [], "moving the cursor reads nothing"

        screen.detail_delay = 0.05
        await highlight(pilot, rig.app, local)
        await highlight(pilot, rig.app, first)
        await wait_for(pilot, lambda: "synthetic demo" in static_text(rig.app, "#info"))
        publisher = first.split(".", 1)[0]
        assert f" · {publisher} — " in static_text(rig.app, "#info"), "the publisher is visible"
        await pilot.press("d")
        await pilot.pause()
        assert isinstance(rig.app.screen, DetailsDialog)
        text = static_text(rig.app, "#details-body")
        assert "synthetic demo package" in text
        assert "Homepage:  https://example.com/" in text
        await pilot.press("escape")
        await pilot.pause()
        assert catalog.asked == [first], "only the row the cursor rests on is read"

        await highlight(pilot, rig.app, local)
        assert "No description available." in static_text(rig.app, "#info")
        await highlight(pilot, rig.app, first)
        await settle(pilot)
        assert catalog.asked == [first], "descriptions are cached; local rows never ask"

        catalog.fail_next = "details"
        await highlight(pilot, rig.app, second)
        await wait_for(pilot, lambda: "could not be read" in static_text(rig.app, "#info"))


@pytest.mark.parametrize(
    "gone", ["#grid", "#loading", "#info", "#info-loading", "#types", "#status"]
)
async def test_ux_01_a_read_that_ends_while_closing_is_ignored(gone: str) -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        screen = main_screen(rig.app)
        await screen.query_one(gone).remove()
        screen._loaded([], [], None)
        screen._details_loaded("Contoso.Late", "No description available.")
        assert screen.state.details["Contoso.Late"] == "No description available."


async def test_ux_27_the_details_dialog_fills_in_when_opened_early() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        main_screen(rig.app).detail_delay = 60
        await highlight(pilot, rig.app, unpinned_upgrade(rig))
        await pilot.press("d")
        await wait_for(pilot, lambda: "Publisher:" in static_text(rig.app, "#details-body"))


# UX-53


class ScriptedReleases(FakeCatalog):
    """A catalog with a version between the installed and available ones."""

    def __init__(self, world: FakeWorld, notes: dict[str, ReleaseNotes]) -> None:
        super().__init__(world)
        self.notes = notes
        self.reads = 0

    @override
    def releases(self, package: Package) -> tuple[str, ...]:
        self._pause("releases")
        return tuple(self.notes)

    @override
    def release_notes(self, package: Package, version: str | None) -> ReleaseNotes:
        self.reads += 1
        return self.notes.get(version or "", ReleaseNotes(version))


def rig_with_releases(notes: dict[str, ReleaseNotes]) -> tuple[Rig, ScriptedReleases, str]:
    """A rig whose first unpinned upgrade goes from 1.0 to 1.2."""
    rig = Rig()
    package_id = unpinned_upgrade(rig)
    entry = rig.world.installed[package_id]
    behind = replace(entry.package, installed_version="1.0", available_version="1.2")
    rig.world.installed[package_id] = replace(entry, package=behind)
    catalog = ScriptedReleases(rig.world, notes)
    rig.app = WingbayApp(
        PackageService(catalog, rig.runner, rig.gateway, pin_store=rig.pins), demo=True
    )
    return rig, catalog, package_id


async def test_ux_53_details_show_what_an_upgrade_changes() -> None:
    newest = ReleaseNotes("1.2", "Fixed [a crash].\n- Faster.", "https://example.com/1.2")
    rig, catalog, package_id = rig_with_releases(
        {"1.1": ReleaseNotes("1.1", "Added themes."), "1.2": newest}
    )

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, package_id)
        assert catalog.reads == 0, "notes are read only for the dialog"
        await pilot.press("d")
        await settle(pilot)

        assert static_text(rig.app, "#details-notes") == (
            "1.2\nFixed [a crash].\n- Faster.\nhttps://example.com/1.2\n\n1.1\nAdded themes."
        )
        await pilot.press("escape", "d")
        await settle(pilot)
        assert "Added themes." in static_text(rig.app, "#details-notes")
        assert catalog.reads == 2, "complete notes are kept"


async def test_ux_53_missing_notes_are_said_once() -> None:
    rig, _, package_id = rig_with_releases({"1.1": ReleaseNotes("1.1")})

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, package_id)
        await pilot.press("d")
        await settle(pilot)

        assert static_text(rig.app, "#details-notes") == (
            "WinGet has no release notes for 1.2, 1.1."
        )


async def test_ux_53_a_failed_read_is_tried_again_next_time() -> None:
    rig, catalog, package_id = rig_with_releases({"1.2": ReleaseNotes("1.2", "Added themes.")})

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, package_id)
        catalog.fail_next = "releases"
        await pilot.press("d")
        await settle(pilot)
        assert static_text(rig.app, "#details-notes") == "The release notes could not be read."

        await pilot.press("escape", "d")
        await settle(pilot)
        assert "Added themes." in static_text(rig.app, "#details-notes")


async def test_ux_53_long_notes_scroll_with_j_and_k() -> None:
    long = "\n".join(f"Fixed bug {n}." for n in range(80))
    rig, _, package_id = rig_with_releases({"1.2": ReleaseNotes("1.2", long)})

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, package_id)
        await pilot.press("d")
        await settle(pilot)
        dialog = rig.app.screen.query_one("#details-dialog")
        await pilot.press("j", "j", "k")
        await pilot.pause()
        assert dialog.scroll_y == 1


async def test_ux_22_help_scrolls_as_one_page() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("question_mark")
        await settle(pilot)
        for table in rig.app.screen.query(DataTable):
            assert table.size.height == table.virtual_size.height, f"#{table.id} shows every row"
            assert table.size.width >= table.virtual_size.width, f"#{table.id} is not cut"


# UX-13 (layout parity)


THEME_SCREENS = {
    "grid": (),
    "review": ("a", "u", "enter"),
    "pin": ("P",),
    "help": ("question_mark",),
    "details": ("d",),
}


@pytest.mark.parametrize("screen", THEME_SCREENS)
async def test_ux_13_themes_change_colors_only(screen: str) -> None:
    regions: dict[str, dict[str, object]] = {}
    for theme in ("dark", "light", "black"):
        rig = Rig()
        app = WingbayApp(rig.service, theme_name=theme, demo=True, desktop=rig.desktop)
        async with app.run_test(size=SIZE) as pilot:
            await settle(pilot)
            # Apps run one after another in one event loop; start each from the grid.
            grid(app).focus()
            await pilot.pause()
            await pilot.press(*THEME_SCREENS[screen])
            await settle(pilot)
            regions[theme] = {
                f"{type(w).__name__}#{w.id}[{n}]": w.region
                for n, w in enumerate(app.screen.query("*"))
                if w.display
            }
    assert regions["dark"] == regions["light"] == regions["black"]


# UX-19 (filter bar)


async def test_ux_19_type_filter_bar_sits_at_the_bottom_with_its_keys() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        screen = main_screen(rig.app)
        bar = screen.query_one("#types", Static)
        table = grid(rig.app)
        assert bar.region.y >= table.region.bottom, "the bar is under the grid"
        status = screen.query_one("#status").region
        assert (bar.region.y, bar.region.right) == (status.y, status.x), "one bar"
        text = str(bar.render())
        counts = screen.state.counts()
        for kind in list(TypeFilter)[:3]:
            assert f"{kind.key} {kind.label} ({counts[kind]})" in text
        assert text.rstrip().endswith("4 Available  5 All"), (
            "Available and All count after a search"
        )

        offset = text.index("3 Pinned")
        await pilot.click("#types", offset=(offset + 1 + bar.region.x - bar.content_region.x, 0))
        await pilot.pause()
        assert screen.state.type is TypeFilter.PINNED, "a click picks a filter"

        await pilot.press("5")
        await pilot.pause()
        assert (table.row_count, empty_text(rig.app)) == (0, ALL_PROMPT), "All needs a filter"
        assert "Type to search" in screen.query_one("#filter", Input).placeholder
        await pilot.press("slash", *"contoso", "enter")
        await settle(pilot)
        visible = screen.state.visible()
        assert {p.is_installed for p in visible} == {True, False}, "installed and new"
        assert empty_text(rig.app) is None


# UX-30


async def test_ux_30_a_stale_pin_has_its_own_state_and_only_unpins() -> None:
    rig = Rig()
    stale = rig.world.stale_pins[0]

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        state = grid_state(rig.app)
        table = grid(rig.app)
        await show_type(pilot, TypeFilter.PINNED)
        assert str(table.get_cell(stale, "state")) == "Pin Only"
        assert str(table.get_cell(stale, "admin")) == "", "no action, so no Admin value"
        await show_type(pilot, TypeFilter.INSTALLED)
        assert stale not in column(table, "id")
        await show_type(pilot, TypeFilter.PINNED)
        await highlight(pilot, rig.app, stale)
        assert "only an unpin (p) applies" in static_text(rig.app, "#info")
        await pilot.press("u", "i", "r")
        assert len(state.queue) == 0
        assert sum("only an unpin (p) applies" in n for n in notes_of(rig.app)) == 3
        await pilot.press("p")
        assert str(table.get_cell(stale, "queue")) == "Unpin"
        await run_queue(pilot, rig.app)
        assert stale not in {pin.package_id for pin in rig.pins.pins()}


# UX-31


async def test_ux_31_search_rows_show_first_and_versions_fill_in() -> None:
    world = FakeWorld.generate(40)
    gate = threading.Event()

    class SlowVersions(FakeCatalog):
        @override
        def versions(self, packages: Sequence[Package]) -> dict[str, str]:
            gate.wait(timeout=5)
            return super().versions(packages)

    catalog = SlowVersions(world, versions=False)
    service = PackageService(catalog, FakeRunner(world), FakeBrokerGateway(world))
    app = WingbayApp(service, demo=True)
    found = [e.package for e in world.catalog.values() if e.package.id not in world.installed]
    local = next(p for p in found if p.source == "winget")
    remote = next(p for p in found if p.source == "msstore")

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("5", "slash", *local.id, "enter")
        table = grid(app)
        await wait_for(pilot, lambda: local.id in column(table, "id"), then_settle=False)
        assert str(table.get_cell(local.id, "available")) == "…", "rows show before versions"
        gate.set()
        await settle(pilot)
        assert str(table.get_cell(local.id, "available")) == local.available_version

        await pilot.press("escape", "slash", *("backspace",) * len(local.id), *remote.id, "enter")
        await settle(pilot)
        assert remote.id in column(table, "id"), "network sources join the results"
        assert str(table.get_cell(remote.id, "available")) == remote.available_version


# UX-32

MANIFESTS = RiskySetting(
    "LocalManifestFiles",
    "--manifest",
    "install from unreviewed manifest files on this PC",
    "To turn it off (admin terminal):\n  winget settings --disable LocalManifestFiles",
)
HASHES = RiskySetting(
    "InstallerHashOverride",
    "--ignore-security-hash",
    "run an installer whose hash does not match its manifest",
    "To turn it off (admin terminal):\n  winget settings --disable InstallerHashOverride",
)


async def test_ux_32_a_risky_setting_is_explained_once_before_a_run() -> None:
    rig = Rig()
    rig.probe.risks = (MANIFESTS,)

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a", "u")
        assert "LocalManifestFiles" in static_text(rig.app, "#review-notes")
        before = rig.snapshot()
        await pilot.press("enter")
        await wait_for(pilot, lambda: showing(rig.app, RiskDialog), then_settle=False)
        lines = " ".join(str(w.render()) for w in rig.app.screen.query(".risk-line"))
        assert "--manifest" in lines
        assert "winget settings --disable LocalManifestFiles" in lines
        await pilot.press("enter")
        await settle(pilot)
        assert rig.app.screen is review, "Enter goes back"
        assert rig.snapshot() == before, "going back runs nothing"
        assert rig.acknowledgements.names == {INSTALLER_NOTICE}, "going back accepts nothing"
        await pilot.press("enter")
        await wait_for(pilot, lambda: showing(rig.app, RiskDialog), then_settle=False)
        await pilot.press("right", "enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        assert summary_of(rig.app).results, "the run went ahead"
        assert rig.acknowledgements.names == {INSTALLER_NOTICE, "LocalManifestFiles"}
        assert rig.gateway.prompts == 1, "the broker runs with the setting on"

    again = rig.service.propose(review.proposal.requests)
    assert again.risks == (), "an accepted setting is not asked about again"


async def test_ux_32_only_a_newly_enabled_setting_asks_again() -> None:
    rig = Rig()
    rig.probe.risks = (MANIFESTS, HASHES)
    rig.acknowledgements.names.add("LocalManifestFiles")

    async with rig.app.run_test(size=SIZE) as pilot:
        await open_review(pilot, "a", "u")
        await pilot.press("enter")
        await wait_for(pilot, lambda: showing(rig.app, RiskDialog), then_settle=False)
        lines = " ".join(str(w.render()) for w in rig.app.screen.query(".risk-line"))
        assert "InstallerHashOverride" in lines
        assert "LocalManifestFiles" not in lines


async def test_ux_32_an_answer_that_cannot_be_saved_still_runs_and_says_so() -> None:
    rig = Rig()
    rig.probe.risks = (MANIFESTS,)
    rig.acknowledgements.fail = True

    async with rig.app.run_test(size=SIZE) as pilot:
        await open_review(pilot, "a", "u")
        await pilot.press("enter")
        await wait_for(pilot, lambda: showing(rig.app, RiskDialog), then_settle=False)
        await pilot.press("right", "enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        assert any("will ask again" in note for note in notes_of(rig.app))


# UX-33


async def test_ux_33_escape_closes_a_problem_before_its_usual_job() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("slash", *"contoso", "escape")
        await settle(pilot)
        box = rig.app.screen.query_one("#filter", Input)
        rig.app.notify("Something to read", severity="error")
        await pilot.pause()
        await pilot.press("escape")
        await settle(pilot)
        assert notes_of(rig.app) == [], "Escape closes the problem"
        assert box.value == "contoso", "and does nothing else while one showed"
        await pilot.press("escape")
        await settle(pilot)
        assert box.value == "", "the next Escape does its usual job"


# UX-34


async def test_ux_34_history_lists_every_step_newest_first() -> None:
    rig = Rig()
    first, second = [
        i
        for i, e in rig.world.installed.items()
        if e.package.is_upgradable and not e.package.pinned and "Broken" not in i
    ][:2]

    async with rig.app.run_test(size=SIZE) as pilot:
        for target in (first, second):
            await settle(pilot)
            await highlight(pilot, rig.app, target)
            await pilot.press("u")
            await run_queue(pilot, rig.app)
            await pilot.press("escape")
            await settle(pilot)
        await pilot.press("h")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, HistoryScreen))
        history = rig.app.screen
        assert isinstance(history, HistoryScreen)
        assert [e.package_id for e in history.shown] == [second, first], "newest first"
        assert history.shown[0].status == "succeeded"
        await pilot.press("slash", *first.split(".")[-1].lower())
        await settle(pilot)
        assert [e.package_id for e in history.shown] == [first]
        await pilot.press("enter", "enter")
        await settle(pilot)
        assert LOG_GONE in notes_of(rig.app), "a log that was not kept says so"
        await pilot.press("escape")
        await pilot.press("escape")
        await settle(pilot)
        assert len(history.shown) == 2, "Escape clears the filter first"
        await pilot.press("escape")
        await settle(pilot)
        assert isinstance(rig.app.screen, MainScreen)


async def test_ux_34_an_empty_history_says_so() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("h")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, HistoryScreen))
        assert "No history yet" in static_text(rig.app, "#history-detail")


async def test_ux_34_enter_opens_a_kept_log(tmp_path: Path) -> None:
    rig = Rig(logs=tmp_path)
    target = unpinned_upgrade(rig)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, target)
        await pilot.press("u")
        await run_queue(pilot, rig.app)
        await pilot.press("escape")
        await settle(pilot)
        await pilot.press("h")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, HistoryScreen))
        assert rig.history.saved[0].log is not None
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, HistoryLogScreen))
        opened = rig.app.screen
        assert isinstance(opened, HistoryLogScreen)
        assert any("Command:" in line for line in opened.lines)
        assert not any("Wingbay run" in line for line in opened.lines), "only this step's lines"
        await pilot.press("escape")
        await settle(pilot)
        assert isinstance(rig.app.screen, HistoryScreen)
        await pilot.press("o")
        assert rig.desktop.opened == [rig.history.saved[0].run_log]


def test_ux_34_an_entry_from_before_one_log_per_run_opens_its_own_log(tmp_path: Path) -> None:
    old = tmp_path / "001-Contoso.Tool.log"
    old.write_text("upgrade Contoso Tool\nresult: done\n", encoding="utf-8")
    entry = HistoryEntry(
        time="2026-01-01T12:00:00+00:00",
        action="upgrade",
        package_id="Contoso.Tool",
        name="Contoso Tool",
        from_version="1.0",
        to_version="1.1",
        route="user",
        status="succeeded",
        log=str(old),
    )

    assert HistoryScreen._log_lines(entry) == ["upgrade Contoso Tool", "result: done"]


# UX-35


def regions(app: WingbayApp) -> dict[str, Region]:
    return {
        name: app.screen.query_one(name).region
        for name in ("#filter", "#grid", "#info", "#bar", "Footer")
    }


async def test_ux_35_one_row_queue_changes_say_nothing() -> None:
    rig = Rig()
    target = unpinned_upgrade(rig)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, target)
        for _ in range(10):
            await pilot.press("u")
            await pilot.pause()
        await settle(pilot)
        assert notes_of(rig.app) == [], "the Queue column already shows it"
        assert static_text(rig.app, "#status") == "0 Selected · 0 Queued"


async def test_ux_35_a_bulk_change_says_one_line_and_moves_nothing() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await show_type(pilot, TypeFilter.INSTALLED)
        before = regions(rig.app)
        await pilot.press("A", "u")
        await wait_for(pilot, lambda: showing(rig.app, ConfirmPinned))
        await pilot.press("right", "enter")
        await settle(pilot)
        line = rig.app.screen.query_one(MessageLine)
        assert popups_of(rig.app) == [], "a routine result is no popup"
        assert line.display
        assert "Queued Upgrade" in line.text
        assert "Skips" in line.text
        assert regions(rig.app) == before, "the message line moves nothing"
        assert line.region.y == before["#info"].y, "it covers the package line only"
        assert line.region.height == 1
        await pilot.press("down")
        await pilot.pause()
        assert not line.display, "the next key clears it"


async def test_ux_35_problems_wait_in_order_and_never_stack() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        rig.app.notify("First problem", severity="error")
        rig.app.notify("Second problem", severity="error")
        await pilot.pause()
        assert popups_of(rig.app) == ["First problem"], "one on screen, the oldest first"
        assert rig.app._notifications.__iter__().__next__().title == "1 of 2"
        await pilot.press("escape")
        await pilot.pause()
        assert popups_of(rig.app) == ["Second problem"], "the next shows once one is read"
        await pilot.press("escape")
        await pilot.pause()
        assert popups_of(rig.app) == []


async def test_ux_35_each_startup_notice_is_its_own_problem() -> None:
    rig = Rig()
    notices = ["theme must be one of", "The wgb command is missing from the bin folder."]
    app = WingbayApp(rig.service, demo=True, notices=notices)

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        assert popups_of(app) == ["theme must be one of"]
        assert [problem.message for problem in app.problems] == notices
        await pilot.press("escape")
        await pilot.pause()
        assert popups_of(app) == [notices[1]], (
            "a broken command is not hidden by a settings warning"
        )


async def test_ux_35_repeats_count_up_instead_of_stacking() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        for _ in range(3):
            rig.app.notify("Cannot reach the source", severity="error")
        await pilot.pause()
        assert popups_of(rig.app) == ["Cannot reach the source (3 times)"]
        assert len(rig.app.problems) == 1


async def test_ux_35_a_problem_survives_screens_and_time() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        rig.app.notify("Cannot read packages", severity="error")
        await pilot.pause()
        notification = next(iter(rig.app._notifications))
        assert notification.timeout >= 3600, "a problem does not expire"
        await pilot.press("question_mark")
        await pilot.pause()
        assert isinstance(rig.app.screen, HelpScreen)
        assert popups_of(rig.app) == ["Cannot read packages"]


async def test_ux_35_a_click_dismisses_the_problem_shown() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        rig.app.notify("First problem", severity="error")
        rig.app.notify("Second problem", severity="error")
        # Tests run without toasts on screen; a click on one makes this same call.
        rig.app._unnotify(next(iter(rig.app._notifications)), refresh=False)
        await pilot.pause()
        await pilot.pause()
        assert popups_of(rig.app) == ["Second problem"]


def test_ux_35_problems_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    app = Rig().app
    with caplog.at_level(logging.WARNING, logger="wingbay.tui.app"):
        app.notify("Cannot read packages", severity="error")
    assert "Cannot read packages" in caplog.text


# UX-36


async def test_ux_36_review_shows_dependencies_as_their_own_steps() -> None:
    rig = Rig()
    parents = upgradable_ids(rig.world)
    parent = rig.world.installed[parents[0]].package
    dependency = next(
        e.package for k, e in rig.world.catalog.items() if k not in rig.world.installed
    )
    entries = [CatalogEntry(p, p, None, "winget") for p in parents[1:]]
    entries += [
        CatalogEntry(parent.id, parent.name, None, "winget", (Dependency(dependency.id),)),
        CatalogEntry(dependency.id, dependency.name, dependency.available_version, "winget"),
    ]
    rig.service.dependency_reader = FakeManifests(entries)

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a", "u")
        steps = {i.package.id: i for i in review.proposal.plan.items}
        added, needing = steps[dependency.id], steps[parent.id]
        assert added.seq < needing.seq
        assert needing.needs == (added.seq,)
        table = review.query_one("#plan", DataTable)
        why = {
            str(table.get_row_at(r)[2]): str(table.get_row_at(r)[5]) for r in range(table.row_count)
        }
        assert f"needed by {parent.name}".lower() in why[dependency.name].lower()
        assert f"needs {dependency.name.lower()} first" in why[parent.name].lower()
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = summary_of(rig.app)
        assert summary.results[added.seq].status is ItemStatus.SUCCEEDED
        assert rig.world.installed[dependency.id].package.is_installed


# UX-38


async def test_ux_38_p_pins_an_unpinned_row_and_unpins_a_pinned_one() -> None:
    rig = Rig()
    pinned = next(i for i, e in rig.world.installed.items() if e.package.pinned)
    free = next(i for i, e in rig.world.installed.items() if not e.package.pinned)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        table = grid(rig.app)
        for package_id, step in ((free, "Pin"), (pinned, "Unpin")):
            await highlight(pilot, rig.app, package_id)
            await pilot.press("p")
            await pilot.pause()
            assert isinstance(rig.app.screen, MainScreen), "p asks nothing"
            assert str(table.get_cell(package_id, "queue")) == step
            await pilot.press("p")
            await pilot.pause()
            assert str(table.get_cell(package_id, "queue")) == "", "p again dequeues it"


async def test_ux_38_shift_p_picks_the_kind_and_never_dequeues() -> None:
    rig = Rig()
    pinned = next(i for i, e in rig.world.installed.items() if e.package.pinned)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        queue = grid_state(rig.app).queue
        await highlight(pilot, rig.app, pinned)
        for key, kind in (("2", PinKind.BLOCKING), ("1", PinKind.PINNING)):
            await pilot.press("P")
            await pilot.pause()
            dialog = rig.app.screen
            assert isinstance(dialog, PinDialog)
            assert dialog.pinned
            await pilot.press(key, "enter")
            await pilot.pause()
            assert [pin.kind for pin in queue.pins()] == [kind], "a kind changes the pin"
        for _ in range(2):
            await pilot.press("P", "enter")
            await pilot.pause()
            assert queue.steps(pinned) == (Step.UNPIN,), "Queue Unpin leaves an unpin queued"


async def test_ux_38_p_pins_the_whole_selection() -> None:
    rig = Rig()
    first, second = [i for i, e in rig.world.installed.items() if not e.package.pinned][:2]

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        state = grid_state(rig.app)
        for package_id in (first, second):
            await highlight(pilot, rig.app, package_id)
            await pilot.press("x")
        await pilot.press("p")
        await pilot.pause()
        assert {pin.package.id for pin in state.queue.pins()} == {first, second}
        assert len(state.selection) == 0


# UX-39


async def test_ux_39_each_type_keeps_its_own_filter_text() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        box = main_screen(rig.app).query_one("#filter", Input)
        await pilot.press("slash", *"fabrikam", "enter")
        await settle(pilot)
        installed_rows = grid(rig.app).row_count
        await show_type(pilot, TypeFilter.AVAILABLE)
        assert box.value == "", "Available has its own text"
        assert empty_text(rig.app) == SEARCH_PROMPT[TypeFilter.AVAILABLE]
        await pilot.press("slash", *"zzzqqq", "enter")
        await settle(pilot)
        assert empty_text(rig.app) == NOTHING_FOUND[TypeFilter.AVAILABLE].format(query="zzzqqq")
        await show_type(pilot, TypeFilter.ALL)
        assert box.value == ""
        await pilot.press("slash", *"zzzqqq", "enter")
        await settle(pilot)
        assert empty_text(rig.app) == NOTHING_FOUND[TypeFilter.ALL].format(query="zzzqqq")
        await show_type(pilot, TypeFilter.INSTALLED)
        assert box.value == "fabrikam"
        assert grid(rig.app).row_count == installed_rows


async def test_ux_39_empty_states_say_why() -> None:
    rig = Rig()
    installed = next(iter(rig.world.installed))

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("slash", *"zzzqqq")
        await pilot.pause()
        assert empty_text(rig.app) == (
            f"{NO_MATCH[TypeFilter.INSTALLED].format(query='zzzqqq')} {CLEAR_HINT}"
        )
        await pilot.press("escape")
        await show_type(pilot, TypeFilter.AVAILABLE)
        await pilot.press("slash", *installed, "enter")
        await settle(pilot)
        assert empty_text(rig.app) == ALL_INSTALLED.format(query=installed)


# UX-40


class FakeBrokerAdmin:
    """A broker that installs and removes in memory; ``fail`` makes both raise."""

    def __init__(self, state: BrokerState = BrokerState.NOT_INSTALLED) -> None:
        self.current = state
        self.calls: list[str] = []
        self.fail = False

    def admin(self) -> BrokerAdmin:
        return BrokerAdmin(lambda: self.current, self.install, self.uninstall)

    def install(self) -> None:
        self.calls.append("install")
        if self.fail:
            msg = "The UAC prompt was declined"
            raise BrokerError(msg)
        self.current = BrokerState.READY

    def uninstall(self) -> None:
        self.calls.append("uninstall")
        self.current = BrokerState.NOT_INSTALLED


def settings_app(
    rig: Rig,
    broker: FakeBrokerAdmin | None = None,
    saved: list[tuple[str, str, str | int]] | None = None,
) -> WingbayApp:
    files = (("settings file", Path("C:/Synthetic/config.toml")),)
    return WingbayApp(
        rig.service,
        demo=True,
        desktop=rig.desktop,
        save_setting=None if saved is None else lambda t, k, v: saved.append((t, k, v)),
        preferences=Preferences(files=files),
        broker=broker.admin() if broker is not None else None,
    )


def settings_rows(app: WingbayApp) -> dict[str, str]:
    screen = app.screen
    assert isinstance(screen, SettingsScreen)
    return {row.label: row.value for row in screen.rows}


async def highlight_setting(pilot: Pilot[int], app: WingbayApp, label: str) -> None:
    screen = app.screen
    assert isinstance(screen, SettingsScreen)
    index = [row.label for row in screen.rows].index(label)
    screen.query_one("#settings-items", DataTable).move_cursor(row=index)
    await pilot.pause()


async def test_ux_40_comma_opens_settings_and_changes_apply_and_save() -> None:
    rig = Rig()
    saved: list[tuple[str, str, str | int]] = []
    app = settings_app(rig, saved=saved)

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("comma")
        await pilot.pause()
        assert isinstance(app.screen, SettingsScreen)
        rows = settings_rows(app)
        assert rows[labels.SETTING_THEME] == "Dark"
        assert rows[labels.SETTING_LOGS] == "30"
        assert rows["Settings File"] == str(Path("C:/Synthetic/config.toml"))
        await highlight_setting(pilot, app, labels.SETTING_THEME)
        await pilot.press("enter")
        await pilot.pause()
        assert app.theme == LIGHT.name, "the theme applies at once"
        await highlight_setting(pilot, app, labels.SETTING_ROUTE)
        await pilot.press("right")
        await pilot.pause()
        assert rig.service.router.unknown is UnknownRoutePolicy.ADMIN, "from the next Review"
        await highlight_setting(pilot, app, labels.SETTING_LOGS)
        await pilot.press("left")
        await pilot.pause()
        assert settings_rows(app)[labels.SETTING_LOGS] == "10"
        assert saved == [
            ("ui", "theme", "light"),
            ("routing", "unknown", "admin"),
            ("logs", "keep", 10),
        ]
        await highlight_setting(pilot, app, "Settings File")
        await pilot.press("c")
        assert rig.desktop.copied == [str(Path("C:/Synthetic/config.toml"))]
        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(app.screen, MainScreen)


async def test_ux_40_a_setting_that_cannot_be_saved_does_not_change() -> None:
    rig = Rig()

    def refuse(_table: str, _key: str, _value: str | int) -> None:
        msg = "config.toml is not valid TOML"
        raise ConfigurationError(msg)

    app = WingbayApp(rig.service, demo=True, save_setting=refuse)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("comma")
        await pilot.pause()
        await highlight_setting(pilot, app, labels.SETTING_ROUTE)
        await pilot.press("enter")
        await pilot.pause()
        assert settings_rows(app)[labels.SETTING_ROUTE] == "User"
        assert rig.service.router.unknown is UnknownRoutePolicy.USER
        assert any("not valid TOML" in n for n in notes_of(app))


async def test_ux_40_accepted_warnings_can_be_forgotten() -> None:
    rig = Rig()
    rig.acknowledgements.names.add("LocalManifestFiles")
    app = settings_app(rig)

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("comma")
        await pilot.pause()
        assert settings_rows(app)[labels.SETTING_ACCEPTED] == "Installer Notice, LocalManifestFiles"
        await highlight_setting(pilot, app, labels.SETTING_ACCEPTED)
        await pilot.press("enter")
        await pilot.pause()
        assert settings_rows(app)[labels.SETTING_ACCEPTED] == labels.NONE
        assert rig.acknowledgements.names == set()


async def test_ux_40_the_broker_installs_only_after_its_explanation_and_a_yes() -> None:
    rig = Rig()
    broker = FakeBrokerAdmin()
    app = settings_app(rig, broker)

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("comma")
        await pilot.pause()
        assert settings_rows(app)[labels.SETTING_BROKER] == "Not Installed"
        await highlight_setting(pilot, app, labels.INSTALL_BROKER)
        await pilot.press("enter")
        await pilot.pause()
        dialog = app.screen
        assert isinstance(dialog, BrokerSetupDialog)
        assert "%ProgramFiles%\\Wingbay" in static_text(app, "#broker-reason")
        assert "can change anything" in static_text(app, "#broker-reason")
        assert app.focused is not None
        assert app.focused.id == "no", "focus starts on Go Back"
        await pilot.press("enter")
        await pilot.pause()
        assert broker.calls == [], "Enter keeps the default: nothing installs"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("right", "enter")
        await settle(pilot)
        assert broker.calls == ["install"]
        rows = settings_rows(app)
        assert rows[labels.SETTING_BROKER] == "Ready"
        assert labels.REMOVE_BROKER in rows


async def test_ux_40_a_broker_update_does_not_repeat_the_install_risk() -> None:
    rig = Rig()
    app = settings_app(rig, FakeBrokerAdmin(BrokerState.HASH_MISMATCH))

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("comma")
        await pilot.pause()
        await highlight_setting(pilot, app, labels.UPDATE_BROKER)
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, BrokerSetupDialog)
        assert static_text(app, "#broker-banner") == labels.UPDATE_BROKER
        reason = static_text(app, "#broker-reason")
        assert "one UAC prompt" in reason
        assert "can change anything" not in reason


async def test_ux_40_a_declined_broker_prompt_says_so() -> None:
    rig = Rig()
    broker = FakeBrokerAdmin()
    broker.fail = True
    app = settings_app(rig, broker)

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("comma")
        await pilot.pause()
        await highlight_setting(pilot, app, labels.INSTALL_BROKER)
        await pilot.press("enter", "right", "enter")
        await settle(pilot)
        assert settings_rows(app)[labels.SETTING_BROKER] == "Not Installed"
        assert any("declined" in n for n in notes_of(app))


# UX-41


async def test_ux_41_the_first_run_shows_the_installer_notice_once() -> None:
    rig = Rig()
    rig.acknowledgements.names.clear()
    first, second = upgradable_ids(rig.world)[:2]

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, first)
        await open_review(pilot, "u")
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(rig.app.screen, NoticeDialog)
        text = " ".join(str(s.render()) for s in rig.app.screen.query(Static))
        assert "--accept-package-agreements" in text
        assert "not affiliated with or endorsed by Microsoft" in text
        assert rig.app.focused is not None
        assert rig.app.focused.id == "no", "focus starts on Go Back"
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(rig.app.screen, ReviewScreen), "Go Back runs nothing"
        assert rig.runner.ran == []
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("right", "enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        assert INSTALLER_NOTICE in rig.acknowledgements.names
        await pilot.press("escape")
        await settle(pilot)
        await highlight(pilot, rig.app, second)
        await open_review(pilot, "u")
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)


async def test_ux_41_help_says_where_the_name_comes_from_and_what_runs() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("question_mark")
        await settle(pilot)
        about = static_text(rig.app, "#help-about")
        assert about.startswith(messages.NAME_ORIGIN)
        assert "no warranty" in about


# UX-47


PROBLEM = BrokerProblem(reason="The broker is outdated.", fix="Update it.")
BUTTON_DIALOGS: dict[str, Callable[[], ButtonDialog]] = {
    "uninstall": lambda: ConfirmUninstall(["Contoso App"]),
    "uninstall_versions": lambda: ConfirmUninstall(
        [], [InstalledVersions("Contoso.App", "Contoso App", ("2.0", "1.0"))]
    ),
    "pinned": lambda: ConfirmPinned(Step.UPGRADE, ["Contoso App"], others=False),
    "pinned_among_others": lambda: ConfirmPinned(Step.UPGRADE, ["Contoso App"], others=True),
    "broker": lambda: BrokerDialog(PROBLEM, 2),
    "broker_lost": lambda: BrokerLostDialog(PROBLEM, 2),
    "broker_setup": lambda: BrokerSetupDialog(install=True),
    "notice": NoticeDialog,
    "risk": lambda: RiskDialog(
        (RiskySetting("Setting", "--flag", "skip a check", "Turn it off."),)
    ),
}


async def open_dialog(pilot: Pilot[int], dialog: ButtonDialog) -> list[Button]:
    """Show ``dialog`` over the grid, focus its first button, and return its buttons."""
    await settle(pilot)
    pilot.app.push_screen(dialog)
    await wait_for(pilot, lambda: showing(cast("WingbayApp", pilot.app), type(dialog)))
    buttons = list(dialog.query(Button))
    buttons[0].focus()
    await pilot.pause()
    return buttons


def test_ux_47_every_dialog_with_buttons_is_covered() -> None:
    kinds = {type(make()) for make in BUTTON_DIALOGS.values()} | {PinDialog}
    assert set(ButtonDialog.__subclasses__()) == kinds


@pytest.mark.parametrize("name", BUTTON_DIALOGS)
async def test_ux_47_left_and_right_reach_every_button_and_stop_at_the_ends(name: str) -> None:
    app = Rig().app

    async with app.run_test(size=SIZE) as pilot:
        buttons = await open_dialog(pilot, BUTTON_DIALOGS[name]())
        for button in [*buttons[1:], buttons[-1]]:
            await pilot.press("right")
            assert app.focused is button
        for button in [*reversed(buttons[:-1]), buttons[0]]:
            await pilot.press("left")
            assert app.focused is button


@pytest.mark.parametrize("name", BUTTON_DIALOGS)
async def test_ux_47_tab_reaches_every_button(name: str) -> None:
    app = Rig().app

    async with app.run_test(size=SIZE) as pilot:
        buttons = await open_dialog(pilot, BUTTON_DIALOGS[name]())
        for button in buttons[1:]:
            await pilot.press("tab")
            assert app.focused is button
        await pilot.press("shift+tab")
        assert app.focused is buttons[-2]


@pytest.mark.parametrize("name", BUTTON_DIALOGS)
async def test_ux_47_an_arrow_starts_on_the_first_button_when_none_has_focus(name: str) -> None:
    app = Rig().app

    async with app.run_test(size=SIZE) as pilot:
        buttons = await open_dialog(pilot, BUTTON_DIALOGS[name]())
        app.screen.set_focus(None)
        await pilot.press("right")
        assert app.focused is buttons[0]


async def test_ux_47_enter_presses_the_button_moved_to() -> None:
    app = Rig().app
    answers: list[bool | None] = []

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        app.push_screen(ConfirmUninstall(["Contoso App"]), answers.append)
        await wait_for(pilot, lambda: showing(app, ConfirmUninstall))
        await pilot.press("right", "enter")
        await pilot.pause()
        assert answers == [{}]


async def test_ux_47_pin_dialog_arrows_move_buttons_but_edit_the_range() -> None:
    app = Rig().app

    async with app.run_test(size=SIZE) as pilot:
        dialog = PinDialog(["Contoso App"], current=PinKind.GATING, version="1.2")
        cancel, pin = await open_dialog(pilot, dialog)
        await pilot.press("right")
        assert app.focused is pin
        await pilot.press("left")
        assert app.focused is cancel
        box = dialog.query_one("#pin-range", Input)
        box.focus()
        await pilot.press("end", "left")
        assert app.focused is box
        assert box.cursor_position == 2


@pytest.mark.parametrize("name", BUTTON_DIALOGS)
async def test_ux_47_a_mistyped_y_answers_nothing(name: str) -> None:
    app = Rig().app

    async with app.run_test(size=SIZE) as pilot:
        dialog = BUTTON_DIALOGS[name]()
        buttons = await open_dialog(pilot, dialog)
        await pilot.press("y", "Y")
        await pilot.pause()
        assert app.screen is dialog, "the dialog stays open"
        assert app.focused is buttons[0]
        assert not any("(y)" in str(button.label) for button in buttons)


# UX-50


async def test_ux_50_x_selects_and_space_does_nothing() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        state = grid_state(rig.app)
        await pilot.press("space")
        assert len(state.selection) == 0
        await pilot.press("x")
        assert len(state.selection) == 1
        await pilot.press("x")
        assert len(state.selection) == 0, "x again deselects"


async def test_ux_50_q_leaves_every_page_and_stops_at_the_grid(tmp_path: Path) -> None:
    rig = Rig(logs=tmp_path)
    target = unpinned_upgrade(rig)

    async def leave(opened: type[Screen[Any]], back: type[Screen[Any]]) -> None:
        await wait_for(pilot, lambda: showing(rig.app, opened), timeout=10)
        await pilot.press("q")
        await settle(pilot)
        assert isinstance(rig.app.screen, back), f"q leaves {opened.__name__}"

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, target)
        for key, page in (
            ("question_mark", HelpScreen),
            ("d", DetailsDialog),
            ("comma", SettingsScreen),
        ):
            await pilot.press(key)
            await leave(page, MainScreen)
        await open_review(pilot, "u")
        await leave(ReviewScreen, MainScreen)
        assert len(grid_state(rig.app).queue) == 1, "leaving Review keeps the queue"
        await run_queue(pilot, rig.app)
        await pilot.press("enter")
        await leave(LogScreen, SummaryScreen)
        await leave(SummaryScreen, MainScreen)
        await pilot.press("h")
        await wait_for(pilot, lambda: showing(rig.app, HistoryScreen))
        await pilot.press("enter")
        await leave(HistoryLogScreen, HistoryScreen)
        await leave(HistoryScreen, MainScreen)
        await pilot.press("q", "q")
        await settle(pilot)
        assert rig.app.is_running
        assert isinstance(rig.app.screen, MainScreen)


async def test_ux_50_q_never_clears_a_filter() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("slash", "q", "enter", "q")
        await settle(pilot)
        assert main_screen(rig.app).query_one("#filter", Input).value == "q"
        await pilot.press("h")
        await wait_for(pilot, lambda: showing(rig.app, HistoryScreen))
        await pilot.press("slash", "q", "enter")
        box = rig.app.screen.query_one("#history-filter", Input)
        assert box.value == "q", "typed in the filter box"
        await pilot.press("q")
        await settle(pilot)
        assert isinstance(rig.app.screen, MainScreen)
        assert box.value == "q", "q left without clearing"


async def test_ux_50_q_answers_no_dialog() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, up_to_date(rig))
        await open_review(pilot, "r")
        await pilot.press("enter")
        await wait_for(pilot, lambda: showing(rig.app, ConfirmUninstall))
        await pilot.press("q")
        await settle(pilot)
        assert isinstance(rig.app.screen, ConfirmUninstall)
        assert rig.runner.ran == []


# UX-51


def pinned_upgrade(rig: Rig) -> Package:
    """A package with a Pinning pin and an update."""
    return next(
        e.package
        for e in rig.world.installed.values()
        if e.package.pinned and e.package.available_version is not None
    )


@pytest.mark.parametrize(("key", "step"), [("u", Step.UPGRADE), ("r", Step.UNINSTALL)])
async def test_ux_51_an_action_on_a_pinned_package_asks_when_queued(key: str, step: Step) -> None:
    rig = Rig()
    package = pinned_upgrade(rig)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, package.id)
        queue = grid_state(rig.app).queue
        for keys in (("enter",), ("escape",), ("y", "escape")):
            await pilot.press(key)
            await wait_for(pilot, lambda: showing(rig.app, ConfirmPinned))
            assert package.name in static_text(rig.app, "#pinned-names")
            await pilot.press(*keys)
            await wait_for(pilot, lambda: showing(rig.app, MainScreen))
            assert queue.steps(package.id) == (), f"{keys} queues nothing"

        await pilot.press(key)
        await wait_for(pilot, lambda: showing(rig.app, ConfirmPinned))
        await pilot.press("right", "enter")
        await wait_for(pilot, lambda: showing(rig.app, MainScreen))
        assert queue.steps(package.id) == (step,)

        await pilot.press(key)
        await settle(pilot)
        assert isinstance(rig.app.screen, MainScreen), "dequeueing does not ask"
        assert queue.steps(package.id) == ()


@pytest.mark.parametrize(
    ("keys", "others", "pinned"),
    [(("enter",), True, False), (("right", "enter"), True, True), (("escape",), False, False)],
)
async def test_ux_51_a_selection_is_asked_about_once(
    keys: tuple[str, ...], others: bool, pinned: bool
) -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("2", "A")
        state = grid_state(rig.app)
        rows = state.selected()
        held = [p for p in rows if p.pinned]
        free = [p for p in rows if not p.pinned]
        assert held
        assert free
        await pilot.press("u")
        await wait_for(pilot, lambda: showing(rig.app, ConfirmPinned))
        await pilot.press(*keys)
        await wait_for(pilot, lambda: showing(rig.app, MainScreen))

        assert all((p.id in state.queue) is others for p in free)
        assert all((p.id in state.queue) is pinned for p in held)
        assert bool(len(state.selection)) is not others, "going back keeps the selection"


async def test_ux_51_an_unpin_needs_no_confirmation_and_takes_its_upgrade_along() -> None:
    rig = Rig()
    package = pinned_upgrade(rig)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, package.id)
        queue = grid_state(rig.app).queue
        await pilot.press("p", "u")
        await settle(pilot)
        assert isinstance(rig.app.screen, MainScreen)
        assert queue.steps(package.id) == (Step.UNPIN, Step.UPGRADE)

        await pilot.press("p")
        await settle(pilot)
        assert queue.steps(package.id) == (), "no upgrade is left to override the pin unasked"


# UX-52

UNVERIFIED = "WinGet does not verify the publisher name."


def from_winget(rig: Rig) -> str:
    """An installed package whose manifest names a download site."""
    return next(i for i, e in rig.world.installed.items() if e.package.source == "winget")


async def test_ux_52_details_name_the_download_site() -> None:
    rig = Rig()
    manifests = FakeManifests.of(rig.world)
    rig.service.dependency_reader = manifests
    package_id = from_winget(rig)
    site = f"downloads.{package_id.split('.', 1)[0].lower()}.example"

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, package_id)
        await settle(pilot)
        assert manifests.reads == [], "browsing reads no manifest"

        await pilot.press("d")
        await wait_for(
            pilot, lambda: f"Download:  {site}\n" in static_text(rig.app, "#details-body")
        )
        assert UNVERIFIED in static_text(rig.app, "#details-body")

        await pilot.press("escape", "d")
        await settle(pilot)
        assert manifests.reads == [package_id], "a known site is not read again"


async def test_ux_52_an_unreadable_download_site_says_so() -> None:
    rig = Rig()
    rig.service.dependency_reader = FakeManifests()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, from_winget(rig))
        await pilot.press("d")
        await wait_for(
            pilot,
            lambda: "The download site could not be read." in static_text(rig.app, "#details-body"),
        )


async def test_ux_52_store_packages_need_no_note() -> None:
    rig = Rig()
    manifests = FakeManifests.of(rig.world)
    rig.service.dependency_reader = manifests
    store = next(i for i, e in rig.world.installed.items() if e.package.is_msstore)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, store)
        await pilot.press("d")
        await wait_for(pilot, lambda: "Publisher:" in static_text(rig.app, "#details-body"))
        text = static_text(rig.app, "#details-body")
        assert "Download:  Microsoft Store" in text
        assert UNVERIFIED not in text
        assert manifests.reads == []


# UX-54


class GatedService(PackageService):
    """A service whose reads wait, one kind at a time, until the test lets them go."""

    def __init__(self, rig: Rig) -> None:
        super().__init__(FakeCatalog(rig.world), rig.runner, rig.gateway, pin_store=rig.pins)
        self.gates = {
            name: threading.Event() for name in ("installed", "propose", "details", "notes")
        }
        self.broken = ""
        for gate in self.gates.values():
            gate.set()

    def _wait(self, name: str) -> None:
        assert self.gates[name].wait(10), f"the test never let {name} go"
        if self.broken == name:
            msg = f"{name} failed"
            raise AppError(msg)

    @override
    def installed(self) -> list[Package]:
        self._wait("installed")
        return super().installed()

    @override
    def details(self, package: Package) -> PackageDetails:
        self._wait("details")
        return super().details(package)

    @override
    def release_history(self, package: Package) -> Iterator[ReleaseHistory]:
        self._wait("notes")
        yield from super().release_history(package)

    @override
    def propose(
        self,
        requests: Sequence[Request],
        overrides: Mapping[str, Route] | None = None,
        *,
        unpins: Sequence[Pin] = (),
        pins: Sequence[PinRequest] = (),
    ) -> Proposal:
        self._wait("propose")
        return super().propose(requests, overrides, unpins=unpins, pins=pins)


def moving(app: WingbayApp, selector: str) -> bool:
    """Whether the loading bar at ``selector`` shows on the top screen."""
    return app.screen.query_one(selector, LoadingBar).moving


async def test_ux_54_an_empty_list_shows_a_moving_bar_until_it_loads() -> None:
    rig = Rig()
    service = GatedService(rig)
    service.gates["installed"].clear()
    app = WingbayApp(service, demo=True)

    async with app.run_test(size=SIZE) as pilot:
        try:
            await wait_for(pilot, lambda: moving(app, "#loading LoadingBar"), then_settle=False)
            panel, table = app.screen.query_one(LoadingPanel), grid(app)
            assert table.region.contains_region(panel.region), "it sits inside the list"
            assert abs(panel.region.center[0] - table.region.center[0]) <= 1, "in its middle"
            assert not moving(app, "#info-loading"), "one bar at a time"
        finally:
            service.gates["installed"].set()
        await settle(pilot)
        assert empty_text(app) is None
        assert not moving(app, "#loading LoadingBar")


async def test_ux_54_a_refresh_keeps_the_rows_and_shows_the_bar_under_them() -> None:
    rig = Rig()
    service = GatedService(rig)
    app = WingbayApp(service, demo=True)

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        rows = grid(app).row_count
        service.gates["installed"].clear()
        try:
            await pilot.press("R")
            await wait_for(pilot, lambda: moving(app, "#info-loading"), then_settle=False)
            await pilot.press("down")
            await pilot.pause()
            assert static_text(app, "#info") == "Loading packages…", "moving the cursor keeps it"
            assert grid(app).row_count == rows
            assert empty_text(app) is None
        finally:
            service.gates["installed"].set()
        await settle(pilot)
        assert not moving(app, "#info-loading")
        assert "Loading packages" not in static_text(app, "#info")


@pytest.mark.parametrize("broken", ["", "propose"])
async def test_ux_54_preparing_review_shows_the_bar_until_it_opens_or_fails(broken: str) -> None:
    rig = Rig()
    service = GatedService(rig)
    service.broken = broken
    app = WingbayApp(service, demo=True)

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        service.gates["propose"].clear()
        try:
            await pilot.press("r", "enter")
            await wait_for(pilot, lambda: moving(app, "#info-loading"), then_settle=False)
            await pilot.press("down", "enter")
            await pilot.pause()
            assert static_text(app, "#info") == "Reading installer details…"
        finally:
            service.gates["propose"].set()
        await settle(pilot)
        reviews = [s for s in app.screen_stack if isinstance(s, ReviewScreen)]
        assert len(reviews) == (0 if broken else 1), "pressing Enter twice opens one Review"
        bar = main_screen(app).query_one("#info-loading", LoadingBar)
        assert not bar.moving


async def test_ux_54_details_show_the_bar_until_everything_is_read() -> None:
    rig = Rig()
    service = GatedService(rig)
    service.gates["details"].clear()
    service.gates["notes"].clear()
    app = WingbayApp(service, demo=True)

    async with app.run_test(size=SIZE) as pilot:
        try:
            await wait_for(pilot, lambda: grid(app).row_count > 0, then_settle=False)
            await pilot.press("d")
            await wait_for(pilot, lambda: showing(app, DetailsDialog), then_settle=False)
            await wait_for(pilot, lambda: moving(app, "#details-loading"), then_settle=False)
            service.gates["details"].set()
            await wait_for(
                pilot,
                lambda: "synthetic demo" in static_text(app, "#details-body"),
                then_settle=False,
            )
            assert moving(app, "#details-loading"), "the release notes are still on their way"
        finally:
            service.gates["details"].set()
            service.gates["notes"].set()
        await wait_for(pilot, lambda: not moving(app, "#details-loading"))
        assert LOADING_NOTES not in static_text(app, "#details-notes")


async def test_ux_54_details_read_before_the_dialog_is_mounted_leave_no_bar() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)

        class Early(DetailsDialog):
            """A dialog whose facts arrive between its layout and its mount."""

            @override
            def on_mount(self) -> None:
                self.show(Content("Read"), loading=False)
                super().on_mount()

        dialog = Early("Contoso.App", "Contoso App", Content("Loading"), loading=True)
        rig.app.push_screen(dialog)
        await pilot.pause(LOADING_DELAY + 0.2)
        assert static_text(rig.app, "#details-body") == "Read"
        assert not moving(rig.app, "#details-loading")


async def test_ux_54_a_quick_read_shows_no_bar() -> None:
    rig = Rig()
    shown: list[bool] = []

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        bar = main_screen(rig.app).query_one("#info-loading", LoadingBar)
        bar.start()
        shown.append(bar.moving)
        bar.stop()
        await pilot.pause(LOADING_DELAY + 0.1)
        shown.append(bar.moving)
    assert shown == [False, False]


# UX-55 Reading ahead


class SlowProbe(FakeSettingsProbe):
    """A settings probe that counts its reads, and waits for ``release`` in each."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0
        self.release = threading.Event()

    @override
    def risky(self) -> tuple[RiskySetting, ...]:
        self.calls += 1
        assert self.release.wait(10)
        return super().risky()


async def test_ux_55_what_review_needs_is_read_before_enter() -> None:
    rig = Rig()
    probe = SlowProbe()
    probe.release.set()
    rig.service.settings_probe = probe

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("2", "x")
        await wait_for(pilot, lambda: probe.calls == 1)
        await pilot.press("j", "u", "enter")
        await wait_for(pilot, lambda: showing(rig.app, ReviewScreen))

        assert probe.calls == 1, "Review used what was read while the row was selected"


async def test_ux_55_review_shows_the_queue_at_enter_not_the_one_read_ahead() -> None:
    rig = Rig()
    probe = SlowProbe()
    rig.service.settings_probe = probe

    async with rig.app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: grid_state(rig.app).load is Load.LOADED, then_settle=False)
        await pilot.press("2", "x", "u")
        await wait_for(pilot, lambda: probe.calls == 1, then_settle=False)
        # The first read is still on its way when the queue changes and Enter comes.
        await pilot.press("j", "x", "u", "enter")
        probe.release.set()
        await wait_for(pilot, lambda: showing(rig.app, ReviewScreen))

        review = rig.app.screen
        assert isinstance(review, ReviewScreen)
        queued = {r.package.id for r in grid_state(rig.app).queue.requests()}
        assert len(queued) == 2
        assert {i.package.id for i in review.proposal.plan.items} == queued


async def test_ux_55_a_refresh_reads_again() -> None:
    rig = Rig()
    probe = SlowProbe()
    probe.release.set()
    rig.service.settings_probe = probe

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("2", "x", "u")
        await wait_for(pilot, lambda: probe.calls == 1)
        await pilot.press("R")

        await wait_for(pilot, lambda: probe.calls == 2)


async def test_ux_55_nothing_is_read_ahead_without_a_choice() -> None:
    rig = Rig()
    probe = SlowProbe()
    probe.release.set()
    rig.service.settings_probe = probe

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        main = main_screen(rig.app)
        await pilot.press("j", "j", "k")
        await pilot.pause(main.prepare_delay * 2)
        await settle(pilot)

        assert probe.calls == 0
