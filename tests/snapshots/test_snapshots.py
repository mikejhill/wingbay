"""TUI snapshots in every theme at 100x24 and 160x48 (UX-13).

Regenerate after an intended visual change with ``uv run poe snap`` and review
the SVG diff.
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Iterable
from typing import override

import pytest
from textual.pilot import Pilot
from textual.worker import WorkerCancelled

from wingbay.demo import (
    FakeBrokerGateway,
    FakeCatalog,
    FakeManifests,
    FakePins,
    FakeRunner,
    FakeSettingsProbe,
    FakeWorld,
    MemoryHistory,
)
from wingbay.history import HistoryEntry
from wingbay.packages import Package
from wingbay.risks import RiskySetting
from wingbay.runs import BrokerState, PackageService
from wingbay.tui.app import WingbayApp
from wingbay.tui.widgets import LoadingBar

SnapCompare = Callable[..., bool]
SIZES = {"small": (100, 24), "large": (160, 48)}
THEMES = ("dark", "light", "black")


def make_app(
    theme: str,
    broker: BrokerState = BrokerState.READY,
    risks: tuple[RiskySetting, ...] = (),
    history: MemoryHistory | None = None,
) -> WingbayApp:
    world = FakeWorld.generate(40)
    gateway = FakeBrokerGateway(world, broker)
    service = PackageService(
        FakeCatalog(world),
        FakeRunner(world),
        gateway,
        pin_store=FakePins(world),
        settings_probe=FakeSettingsProbe(*risks),
        history_store=history,
        dependency_reader=FakeManifests.of(world),
    )
    return WingbayApp(service, theme_name=theme, demo=True)


# A mixed queue: an uninstall, a pin, an unpin with its upgrade, a stale pin's unpin, and an
# install from a search, which stays listed because it is queued.
QUEUE_KEYS = (
    "down", "down", "r", "down", "p", "3", "p", "u", "down", "p",
    "4", "slash", *"sable", "enter", "i", "slash", *("backspace",) * 5, "escape",
)  # fmt: skip


async def settle(pilot: Pilot[int]) -> None:
    # Let the cursor rest long enough for the detail area to read its description.
    await pilot.pause(0.3)
    for _ in range(3):
        with contextlib.suppress(WorkerCancelled):
            await pilot.app.workers.wait_for_complete()
        await pilot.pause()


def after(*keys: str) -> Callable[[Pilot[int]], object]:
    """Run before the screenshot: let loading finish, press ``keys``, settle again."""

    async def run(pilot: Pilot[int]) -> None:
        await settle(pilot)
        for key in keys:
            await pilot.press(key)
            await settle(pilot)
        # Notifications come and go with time; the screenshot shows the screen under them.
        pilot.app.clear_notifications()
        await pilot.pause()

    return run


def snap(snap_compare: SnapCompare, theme: str, size: str, keys: Iterable[str] = ()) -> bool:
    return snap_compare(make_app(theme), terminal_size=SIZES[size], run_before=after(*keys))


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES)
def test_grid(snap_compare: SnapCompare, theme: str, size: str) -> None:
    assert snap(snap_compare, theme, size, ["x", "down", "x"])


class LateCatalog(FakeCatalog):
    """A catalog whose installed list arrives only once the gate opens."""

    def __init__(self, world: FakeWorld, gate: threading.Event) -> None:
        super().__init__(world)
        self.gate = gate

    @override
    def installed(self) -> list[Package]:
        self.gate.wait(10)
        return super().installed()


@pytest.mark.parametrize("theme", THEMES)
def test_grid_loading(snap_compare: SnapCompare, theme: str) -> None:
    world, gate = FakeWorld.generate(40), threading.Event()
    service = PackageService(LateCatalog(world, gate), FakeRunner(world))
    app = WingbayApp(service, theme_name=theme, demo=True)
    # A still bar, as with Textual's animations turned off.
    app.animation_level = "none"

    async def run(pilot: Pilot[int]) -> None:
        while not pilot.app.screen.query_one("#loading LoadingBar", LoadingBar).moving:
            await pilot.pause(0.05)
        await pilot.pause()

    try:
        assert snap_compare(app, terminal_size=SIZES["small"], run_before=run)
    finally:
        gate.set()


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES)
def test_review(snap_compare: SnapCompare, theme: str, size: str) -> None:
    assert snap(snap_compare, theme, size, ["a", "u", "enter"])


@pytest.mark.parametrize("theme", THEMES)
def test_grid_upgrades_with_bulk_exclusions(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "large", ["2", "a"])


@pytest.mark.parametrize("theme", THEMES)
def test_grid_search_results(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "large", ["5", "slash", *"atlas", "enter"])


@pytest.mark.parametrize("theme", THEMES)
def test_uninstall_confirmation(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "small", ["x", "r", "enter", "enter"])


@pytest.mark.parametrize("theme", THEMES)
def test_pinned_confirmation(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "small", ["2", "A", "u"])


@pytest.mark.parametrize("theme", THEMES)
def test_help(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "small", ["question_mark"])


@pytest.mark.parametrize("theme", THEMES)
def test_settings(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "large", ["comma", "down", "down"])


@pytest.mark.parametrize("theme", THEMES)
def test_grid_pinned(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "large", ["3"])


@pytest.mark.parametrize("theme", THEMES)
def test_pin_dialog(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "small", ["P", "3"])


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES)
def test_grid_with_a_queue(snap_compare: SnapCompare, theme: str, size: str) -> None:
    assert snap(snap_compare, theme, size, [*QUEUE_KEYS, "1"])


@pytest.mark.parametrize("theme", THEMES)
def test_all_without_filter_text_shows_the_queue(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "large", [*QUEUE_KEYS, "5"])


@pytest.mark.parametrize("theme", THEMES)
def test_details_dialog(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "small", ["d"])


@pytest.mark.parametrize("theme", THEMES)
def test_review_of_a_mixed_queue(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "large", [*QUEUE_KEYS, "enter"])


@pytest.mark.parametrize("theme", THEMES)
def test_broker_warning(snap_compare: SnapCompare, theme: str) -> None:
    app = make_app(theme, BrokerState.HASH_MISMATCH)
    keys = after("a", "u", "enter", "enter")
    assert snap_compare(app, terminal_size=SIZES["small"], run_before=keys)


@pytest.mark.parametrize("theme", THEMES)
def test_risk_warning(snap_compare: SnapCompare, theme: str) -> None:
    risk = RiskySetting(
        "LocalManifestFiles",
        "--manifest",
        "install from unreviewed manifest files on this PC",
        "To turn it off (admin terminal):\n  winget settings --disable LocalManifestFiles",
    )
    app = make_app(theme, risks=(risk,))
    keys = after("a", "u", "enter", "enter")
    assert snap_compare(app, terminal_size=SIZES["small"], run_before=keys)


def past(  # noqa: PLR0913 - one keyword per field an entry changes
    day: int,
    action: str,
    package: str,
    status: str,
    *,
    route: str = "user",
    seconds: float = 12.0,
    exit_code: int | None = None,
    message: str = "",
) -> HistoryEntry:
    return HistoryEntry(
        time=f"2026-12-{day:02d}T09:30:00+00:00",
        action=action,
        package_id=f"Contoso.{package}",
        name=f"Contoso {package}",
        from_version="1.0" if action in {"upgrade", "uninstall"} else None,
        to_version="1.1" if action in {"upgrade", "install"} else None,
        route=route,
        status=status,
        exit_code=exit_code,
        message=message,
        seconds=seconds,
    )


@pytest.mark.parametrize("theme", THEMES)
def test_history(snap_compare: SnapCompare, theme: str) -> None:
    history = MemoryHistory(
        past(14, "install", "Atlas", "succeeded", route="admin", seconds=64.0),
        past(15, "pin", "Atlas", "succeeded", route="pins"),
        past(18, "upgrade", "Beacon", "failed", exit_code=-1978335189, route="broker"),
        past(19, "uninstall", "Cinder", "succeeded"),
        past(20, "upgrade", "Delta", "skipped", message="Stopped before it started"),
    )
    app = make_app(theme, history=history)
    assert snap_compare(app, terminal_size=SIZES["large"], run_before=after("h"))


@pytest.mark.parametrize("theme", THEMES)
def test_grid_message_line(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "large", ["2", "A", "u", "right", "enter"])
