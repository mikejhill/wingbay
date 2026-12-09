"""UX contract: one test per promise in docs/design/ux-contract.md, driven through Pilot."""

from __future__ import annotations

import contextlib
import io
import math
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import override

import pytest
from rich.cells import cell_len
from textual.pilot import Pilot
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Button, DataTable, Input, RadioButton, Static, TabbedContent
from textual.widgets._tabbed_content import ContentTab
from textual.widgets.data_table import ColumnKey
from textual.worker import WorkerCancelled

from tests.support.builders import package
from tests.support.desktop import RecordingDesktop
from tests.support.title_case import TitleCase
from wingbay.__main__ import Application
from wingbay.backend.fake import (
    FakeBrokerGateway,
    FakeCatalog,
    FakeEntry,
    FakePins,
    FakeRunner,
    FakeWorld,
)
from wingbay.backend.journal import FileJournal
from wingbay.cli import Cli, ExitCode, Parser
from wingbay.core.pins import Pin, PinKind
from wingbay.core.ports import BrokerState, ProgressSink
from wingbay.core.service import PackageService
from wingbay.exceptions import AppError
from wingbay.models import (
    Action,
    DisplayText,
    InstallerFacts,
    ItemResult,
    ItemStatus,
    Package,
    PlanItem,
    RunSummary,
)
from wingbay.tui.app import WingbayApp
from wingbay.tui.model import Tab
from wingbay.tui.screens.confirm import ConfirmUninstall
from wingbay.tui.screens.help import GLOBAL, KEYS, HelpScreen
from wingbay.tui.screens.log import LogScreen
from wingbay.tui.screens.main import MainScreen
from wingbay.tui.screens.pin import ConfirmUnpin, PinDialog
from wingbay.tui.screens.review import ReviewScreen
from wingbay.tui.screens.run import RunScreen
from wingbay.tui.screens.summary import SummaryScreen
from wingbay.tui.themes import BLACK, DARK, LIGHT
from wingbay.tui.widgets import FitTable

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
        self.service = PackageService(
            FakeCatalog(self.world), self.runner, self.gateway, journal=journal, pin_store=self.pins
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


def summary_of(app: WingbayApp) -> RunSummary:
    screen = app.screen
    assert isinstance(screen, SummaryScreen), f"expected Summary, got {type(screen).__name__}"
    return screen.summary


def static_text(app: WingbayApp, selector: str) -> str:
    return str(app.screen.query_one(selector, Static).render())


async def open_review(pilot: Pilot[int], *keys: str) -> ReviewScreen:
    """Press ``keys`` on the main screen, then Enter, and return Review."""
    await settle(pilot)
    await pilot.press(*keys, "enter")
    await settle(pilot)
    screen = pilot.app.screen
    assert isinstance(screen, ReviewScreen), f"expected Review, got {type(screen).__name__}"
    return screen


def upgradable_ids(world: FakeWorld) -> list[str]:
    return [e.package.id for e in world.installed.values() if e.package.is_upgradable]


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
            screen = main_screen(rig.app)
            table = screen.query_one("#table-updates", DataTable)
            await wait_for(pilot, lambda: table.loading, then_settle=False)
            assert "Loading packages" in static_text(rig.app, "#status")
        finally:
            catalog.gate.set()
        await settle(pilot)
        assert not table.loading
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


def empty_text(app: WingbayApp, view: str) -> str | None:
    """The empty-state text a view shows, or None when it is hidden."""
    empty = main_screen(app).query_one(f"#empty-{view}", Static)
    return str(empty.render()) if empty.display else None


async def test_ux_01_lists_say_loading_until_they_load() -> None:
    rig = Rig()
    catalog = NoUpdatesCatalog(rig.world)
    rig.app = WingbayApp(PackageService(catalog, rig.runner, rig.gateway), demo=True)

    async with rig.app.run_test(size=SIZE) as pilot:
        try:
            await pilot.pause()
            table = main_screen(rig.app).query_one("#table-updates", DataTable)
            await wait_for(pilot, lambda: table.loading, then_settle=False)
            assert empty_text(rig.app, "updates") == "Loading updates…"
            assert empty_text(rig.app, "installed") == "Loading installed packages…"
            assert empty_text(rig.app, "pins") == "Loading pins…"
            assert empty_text(rig.app, "search") == "Type a search and press Enter."
        finally:
            catalog.gate.set()
        await settle(pilot)
        assert empty_text(rig.app, "updates") == "Everything is up to date."
        assert empty_text(rig.app, "installed") is None, "installed rows are shown"
        assert empty_text(rig.app, "pins") is not None
        assert "Loading" not in (empty_text(rig.app, "pins") or "")


async def test_ux_01_a_failed_load_keeps_its_error() -> None:
    world = FakeWorld.generate(10)
    service = PackageService(BrokenCatalog(world), FakeRunner(world), FakeBrokerGateway(world))
    app = WingbayApp(service, demo=True)

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        for view in ("updates", "installed"):
            text = empty_text(app, view) or ""
            assert text.startswith("Cannot read packages: the WinGet module did not answer")
            assert "F5" in text
        assert "unavailable" in (empty_text(app, "pins") or "")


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
        await pilot.press("3", "slash", *"contoso", "enter")
        await settle(pilot)
        assert empty_text(app, "search") == "Search failed: no source answered"


# UX-02


async def test_ux_02_nothing_changes_before_review() -> None:
    rig = Rig()
    before = rig.snapshot()

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a")
        assert rig.snapshot() == before
        assert rig.runner.ran == []
        plan = review.proposal.plan
        table = review.query_one("#plan", DataTable)
        assert table.row_count == len(plan)
        for row, plan_item in enumerate(plan.items):
            cells = [str(c) for c in table.get_row_at(row)]
            assert cells[2] == plan_item.package.name
            assert cells[4] in {"user", "admin", "choose"}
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
        await open_review(pilot, "2", "space")
        await pilot.press("enter")
        await pilot.pause()
        dialog = rig.app.screen
        assert isinstance(dialog, ConfirmUninstall)
        assert rig.app.focused is not None
        assert rig.app.focused.id == "no"
        await pilot.press("tab", "tab", "enter")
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
        await pilot.press("y")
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


# UX-04


async def test_ux_04_one_prompt_and_review_count() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a")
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


async def test_ux_05_bulk_selection_skips_pinned_and_unknown() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("2", "a")
        state = main_screen(rig.app).state
        tab = state[Tab.INSTALLED]
        excluded = [p for p in tab.packages if p.pinned or p.has_unknown_version]
        assert excluded, "the synthetic world has pinned and unknown-version packages"
        assert not any(p.id in tab.selection for p in excluded)
        table = main_screen(rig.app).query_one("#table-installed", DataTable)
        statuses = {str(table.get_cell(p.id, "status")) for p in excluded}
        assert statuses <= {"pinned", "unknown ver"}, "the reason is spelled out"

        await pilot.press("n")
        table.move_cursor(row=table.get_row_index(excluded[0].id))
        await pilot.pause()
        assert "A and I skip it" in static_text(rig.app, "#status"), "the footer explains"
        await pilot.press("space")
        assert excluded[0].id in tab.selection, "one at a time still works"


async def test_ux_05_updates_lists_pinned_packages() -> None:
    rig = Rig()
    pinned = [e.package for e in rig.world.installed.values() if e.package.pinned]
    assert any(p.available_version is not None for p in pinned), (
        "the synthetic world pins an upgradable one"
    )

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        updates = main_screen(rig.app).state[Tab.UPDATES]
        listed = {p.id for p in updates.packages if p.pinned}
        assert {p.id for p in pinned if p.available_version is not None} <= listed, (
            "WinGet hid them"
        )
        await pilot.press("a")
        assert not any(i in updates.selection for i in listed), "select-all leaves pins alone"


async def test_ux_05_blocking_pin_refuses_selection() -> None:
    rig = Rig()
    package = next(e.package for e in rig.world.installed.values() if e.package.pinned)
    rig.pins._pins[package.id] = Pin(package.id, PinKind.BLOCKING, package.source)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        screen = main_screen(rig.app)
        table = screen.query_one("#table-updates", DataTable)
        table.move_cursor(row=table.get_row_index(package.id))
        await pilot.press("space")
        assert package.id not in screen.state[Tab.UPDATES].selection
        notes = [n.message for n in rig.app._notifications]
        assert any("Blocking" in n and "unpin" in n for n in notes), notes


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
        self, item: PlanItem, progress: ProgressSink, installer_log: str | None = None
    ) -> ItemResult:
        self.started.set()
        if not self.release.wait(timeout=10):
            self.killed = True
        return super().run(item, progress, installer_log)


async def test_ux_06_cancel_stops_after_current_item() -> None:
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner)

    async with rig.app.run_test(size=SIZE) as pilot:
        review = await open_review(pilot, "a")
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


# UX-07


async def test_ux_07_failure_continues_and_retry() -> None:
    rig = Rig(broker=BrokerState.NOT_INSTALLED)
    broken = next(i for i in upgradable_ids(rig.world) if "Broken" in i)
    others = [i for i in upgradable_ids(rig.world) if i != broken][:2]

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        screen = main_screen(rig.app)
        state = screen.state[Tab.UPDATES]
        for package_id in [broken, *others]:
            state.selection.toggle(package_id)
        await pilot.press("enter")
        await settle(pilot)
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = summary_of(rig.app)
        assert [i.package.id for i in summary.failed] == [broken]
        assert summary.count(ItemStatus.SUCCEEDED) == len(others)
        rows = rig.app.screen.query_one("#summary-items", DataTable)
        texts = [str(rows.get_row_at(r)[2]) for r in range(rows.row_count)]
        assert any(t.startswith("failed:") and "1603" in t for t in texts)

        await pilot.press("r")
        await settle(pilot)
        review = rig.app.screen
        assert isinstance(review, ReviewScreen)
        assert [i.package.id for i in review.proposal.plan.items] == [broken]


# UX-08


async def test_ux_08_restart_banner() -> None:
    rig = Rig(broker=BrokerState.NOT_INSTALLED)
    restart = next(i for i in upgradable_ids(rig.world) if "Restart" in i)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        screen = main_screen(rig.app)
        screen.state[Tab.UPDATES].selection.toggle(restart)
        await pilot.press("enter")
        await settle(pilot)
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        banner = rig.app.screen.query_one("#reboot-banner", Static)
        assert banner.display
        assert "Restart Windows" in str(banner.render())


# UX-09


SCREEN_BINDINGS = (MainScreen, ReviewScreen, RunScreen, SummaryScreen, LogScreen)


KEY_NAMES = {"space": "space", "slash": "/", "question_mark": "?", "escape": "escape",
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
        if binding.action == "hold":
            continue
        keys = {KEY_NAMES.get(k, k).casefold() for k in binding.key.split(",")}
        in_help = bool(keys & documented)
        assert binding.show or in_help, f"{screen.__name__}: {binding.key} is in neither"
    assert {k for k, _ in GLOBAL} == {"?", "T", "Q"}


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
        await pilot.press("2", "slash")
        screen = main_screen(rig.app)
        assert isinstance(rig.app.focused, Input)
        table = screen.query_one("#table-installed", DataTable)
        total = table.row_count
        await pilot.press(*"fabrikam")
        await pilot.pause()
        assert 0 < table.row_count < total
        ids = [str(table.get_row_at(r)[2]) for r in range(table.row_count)]
        assert all("fabrikam" in i.casefold() for i in ids)
        await pilot.press(*"zzz")
        await pilot.pause()
        assert table.row_count == 0
        assert screen.query_one("#empty-installed", Static).display


# UX-11


HOSTILE = "Contoso\x1b[2J\x07Widget\u202e\r\nNext"


async def test_ux_11_control_characters_stripped() -> None:
    world = FakeWorld.generate(10)
    hostile = package("Contoso.Hostile", name=HOSTILE)
    world.installed[hostile.id] = FakeEntry(hostile, InstallerFacts())
    rig = Rig(world=world)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("2")
        table = main_screen(rig.app).query_one("#table-installed", DataTable)
        name = str(table.get_row(hostile.id)[1])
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
        table = main_screen(rig.app).query_one("#table-updates", DataTable)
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
        review = await open_review(pilot, "a")
        assert review.proposal.plan.admin_items
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = summary_of(rig.app)
        assert summary.results, "the run continued without the broker"
        warning = rig.app.screen.query_one("#summary-warnings", Static)
        assert warning.display
        assert "prompt one by one" in str(warning.render())


async def test_ux_14_missing_broker_is_announced_before_the_run() -> None:
    rig = Rig(broker=BrokerState.NOT_INSTALLED)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        assert "Admin Items Prompt One by One" in static_text(rig.app, "#status")
        await open_review(pilot, "a")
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
        assert "Nothing Changes" in rig.app.sub_title


# UX-16


async def test_ux_16_run_logs_are_visible_during_and_after(tmp_path: Path) -> None:
    world = FakeWorld.generate(40)
    runner = GatedRunner(world)
    rig = Rig(world=world, broker=BrokerState.NOT_INSTALLED, runner=runner, logs=tmp_path)
    broken = next(i for i in upgradable_ids(rig.world) if "Broken" in i)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        main_screen(rig.app).state[Tab.UPDATES].selection.toggle(broken)
        await pilot.press("enter")
        await settle(pilot)
        await pilot.press("enter")
        await wait_for(pilot, runner.started.is_set, then_settle=False)
        assert isinstance(rig.app.screen, RunScreen)
        assert rig.app.screen.query_one("#run-log").display, "the run log shows by default"
        runner.release.set()
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = summary_of(rig.app)
        assert summary.log_dir is not None
        assert "Logs:" in static_text(rig.app, "#summary-hint")
        assert rig.app.screen.query_one("#summary-log").display, "the run log stays visible"
        assert summary.transcript, "the summary keeps every line the run showed"
        assert all(re.match(r"\d\d:\d\d:\d\d \[\d+\]", line) for line in summary.transcript)

        await pilot.press("enter")
        await pilot.pause()
        log = rig.app.screen
        assert isinstance(log, LogScreen)
        text = "\n".join(log.lines())
        assert "1603" in text
        assert "meaning:" in text
        assert "WinGet log:" in text
        assert "--- WinGet Log ---" in text
        assert static_text(rig.app, "#log-command").startswith("$ winget upgrade --exact --id")

        await pilot.press("o")
        assert rig.desktop.opened == [summary.log_dir]
        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(rig.app.screen, SummaryScreen)

        await pilot.press("o")
        assert rig.desktop.opened == [summary.log_dir, summary.log_dir]


# UX-17


async def test_ux_17_winget_command_can_be_copied_everywhere() -> None:
    rig = Rig(broker=BrokerState.NOT_INSTALLED)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await pilot.press("c")
        assert rig.desktop.copied[-1].startswith("winget upgrade --exact --id ")

        review = await open_review(pilot, "space")
        assert static_text(rig.app, "#review-command").startswith("WinGet Command (C Copies):")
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
        table = app.screen.query_one("#table-updates", DataTable)
        await wait_for(pilot, lambda: table.row_count > 0, then_settle=False)
        cells = {str(table.get_row_at(r)[6]) for r in range(table.row_count)}
        assert cells == {"…"}, "the list shows before installer details arrive"

        gate.set()
        await settle(pilot)
        cells = {str(table.get_row_at(r)[6]) for r in range(table.row_count)}
        assert cells <= {"Admin", "User", "May prompt", "Unknown"}
        assert "Admin" in cells
        assert "User" in cells
        installed = app.screen.query_one("#table-installed", DataTable)
        assert "…" not in {str(installed.get_row_at(r)[6]) for r in range(installed.row_count)}


# UX-19


async def test_ux_19_tab_and_shift_tab_switch_views() -> None:
    rig = Rig()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        screen = main_screen(rig.app)

        seen = []
        for _ in range(4):
            await pilot.press("tab")
            await pilot.pause()
            seen.append(screen.query_one("#tabs", TabbedContent).active)
            assert rig.app.focused is screen.query_one(f"#table-{seen[-1]}", DataTable)
        assert seen == ["installed", "search", "pins", "updates"], "Tab wraps after Pins"

        await pilot.press("shift+tab")
        await pilot.pause()
        assert screen.query_one("#tabs", TabbedContent).active == "pins"
        await pilot.press("shift+tab")
        await pilot.pause()
        assert screen.query_one("#tabs", TabbedContent).active == "search"

        await pilot.press("slash")
        assert isinstance(rig.app.focused, Input), "/ still focuses the filter"
        await pilot.press("shift+tab")
        await pilot.pause()
        assert screen.query_one("#tabs", TabbedContent).active == "installed"
        assert rig.app.focused is screen.query_one("#table-installed", DataTable)


# UX-20


def unpinned_upgrade(rig: Rig) -> str:
    return next(
        i
        for i, e in rig.world.installed.items()
        if e.package.is_upgradable and not e.package.pinned and "Broken" not in i
    )


async def highlight(pilot: Pilot[int], app: WingbayApp, tab: Tab, package_id: str) -> None:
    table = main_screen(app).query_one(f"#table-{tab.value}", DataTable)
    table.move_cursor(row=table.get_row_index(package_id))
    await pilot.pause()


async def test_ux_20_pin_with_a_range_then_unpin() -> None:
    rig = Rig()
    target = unpinned_upgrade(rig)

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, Tab.UPDATES, target)
        await pilot.press("p")
        await pilot.pause()
        assert isinstance(rig.app.screen, PinDialog)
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
        pins = {pin.package_id: pin for pin in rig.pins.pins()}
        assert pins[target].kind is PinKind.GATING
        assert pins[target].version == "1.*"
        screen = main_screen(rig.app)
        updates = screen.query_one("#table-updates", DataTable)
        assert str(updates.get_row(target)[7]) == "pinned", "the lists show the new pin"

        await pilot.press("4")
        await pilot.pause()
        pin_table = screen.query_one("#table-pins", DataTable)
        assert rig.app.focused is pin_table
        key = MainScreen.pin_key(pins[target])
        row = [str(cell) for cell in pin_table.get_row(key)]
        source = rig.world.installed[target].package.source
        assert row[2:] == [target, row[3], source, "Gating", "1.*"]
        pin_table.move_cursor(row=pin_table.get_row_index(key))
        await pilot.press("P")
        await pilot.pause()
        assert isinstance(rig.app.screen, ConfirmUnpin)
        await pilot.press("y")
        await settle(pilot)
        assert target not in {pin.package_id for pin in rig.pins.pins()}


async def test_ux_20_bulk_pin_reports_each_failure() -> None:
    rig = Rig()
    broken = next(i for i in rig.world.installed if "Broken" in i)
    fine = next(
        i for i, e in rig.world.installed.items() if not e.package.pinned and "Broken" not in i
    )

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        state = main_screen(rig.app).state[Tab.INSTALLED].selection
        state.toggle(broken)
        state.toggle(fine)
        await pilot.press("2", "p")
        await pilot.pause()
        dialog = rig.app.screen
        assert isinstance(dialog, PinDialog)
        assert "Pin 2 Packages" in static_text(rig.app, "#pin-banner")
        await pilot.press("2", "enter")  # Blocking
        await settle(pilot)

        pins = {pin.package_id: pin for pin in rig.pins.pins()}
        assert pins[fine].kind is PinKind.BLOCKING
        assert broken not in pins
        notes = [n.message for n in rig.app._notifications]
        assert any("Pinned 1" in n and "1 failed" in n and broken in n for n in notes)


async def test_ux_20_escape_pins_nothing() -> None:
    rig = Rig()
    target = unpinned_upgrade(rig)
    before = rig.pins.pins()

    async with rig.app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await highlight(pilot, rig.app, Tab.UPDATES, target)
        await pilot.press("p", "escape")
        await settle(pilot)

        assert rig.pins.pins() == before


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
        await open_review(pilot, "a")
        await pilot.press("enter")
        await wait_for(pilot, runner.started.is_set, then_settle=False)
        await pilot.pause()
        table = rig.app.screen.query_one("#run-items", FitTable)
        assert "running…" in [str(v) for v in table.get_column("status")]
        assert_columns_fit(table, ["seq", "action", "route", "status", "detail"])
        runner.release.set()
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        summary = rig.app.screen.query_one("#summary-items", FitTable)
        assert_columns_fit(summary, ["package", "action", "result"])


async def test_ux_21_list_columns_fit_and_refit_on_resize() -> None:
    rig = Rig()

    async with rig.app.run_test(size=(120, 36)) as pilot:
        await settle(pilot)
        table = main_screen(rig.app).query_one("#table-updates", FitTable)
        short = ["mark", "installed", "available", "source", "admin", "status"]
        assert_columns_fit(table, short)
        name_at_120 = table.columns[ColumnKey("name")].width
        await pilot.resize_terminal(200, 36)
        await settle(pilot)
        assert_columns_fit(table, [*short, "name", "id"])
        assert table.columns[ColumnKey("name")].width > name_at_120, "Name takes the new room"
        review = await open_review(pilot, "a")
        assert_columns_fit(review.query_one("#plan", FitTable), ["seq", "action", "route"])


# UX-22


HEADINGS = ("#help-title", "#help-legend-title", "#pin-banner", "#confirm-banner",
            "#review-summary", "#summary-headline", "#run-status")  # fmt: skip


def widget_labels(widget: Widget) -> dict[str, str]:
    """The labels one widget shows: tab, button, column header, and border title."""
    where = f"{type(widget).__name__}#{widget.id}"
    found: dict[str, str] = {}
    if isinstance(widget, (ContentTab, Button, RadioButton)):
        found[where] = str(widget.label)
    elif isinstance(widget, DataTable) and widget.show_header:
        for key, column in widget.columns.items():
            found[f"{where} column {key.value}"] = column.label.plain
    if widget.border_title is not None:
        found[f"{where} border"] = str(widget.border_title)
    return found


def label_problems(app: WingbayApp) -> dict[str, list[str]]:
    """Labels on the current screen that are not Title Case, by where they are."""
    screen = app.screen
    found: dict[str, str] = {"sub-title": app.sub_title}
    for name, active in screen.active_bindings.items():
        # Only keys WinGBay's classes declare; Textual's built-in keys keep its wording.
        owner = type(active.node)
        ours = owner.__module__.startswith("wingbay")
        if ours and active.binding in vars(owner).get("BINDINGS", []):
            found[f"key {name}"] = active.binding.description
    for widget in screen.query("*"):
        found.update(widget_labels(widget))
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
            assert label_problems(rig.app) == {}, f"after {keys} on {seen[-1]}"

        for view in "1234":
            await check(view)
        await check("question_mark")
        await check("escape", "1", "p")
        await check("escape")
        await check("4", "P")
        await check("escape", "2", "space", "enter")
        await check("enter")
        await check("escape", "escape", "n", "1", "a", "enter")
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(rig.app.screen, SummaryScreen), timeout=10)
        await check()
        assert {"HelpScreen", "PinDialog", "ConfirmUnpin", "ReviewScreen"} <= set(seen)
        assert {"ConfirmUninstall", "SummaryScreen"} <= set(seen)
