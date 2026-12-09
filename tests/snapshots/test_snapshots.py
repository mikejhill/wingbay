"""TUI snapshots in every theme at 100x24 and 160x48 (UX-13).

Regenerate after an intended visual change with ``uv run poe snap`` and review
the SVG diff.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterable

import pytest
from textual.pilot import Pilot
from textual.worker import WorkerCancelled

from wingbay.backend.fake import (
    FakeBrokerGateway,
    FakeCatalog,
    FakePins,
    FakeRunner,
    FakeWorld,
)
from wingbay.core.service import PackageService
from wingbay.tui.app import WingbayApp

SnapCompare = Callable[..., bool]
SIZES = {"small": (100, 24), "large": (160, 48)}
THEMES = ("dark", "light", "black")


def make_app(theme: str) -> WingbayApp:
    world = FakeWorld.generate(40)
    service = PackageService(
        FakeCatalog(world), FakeRunner(world), FakeBrokerGateway(world), pin_store=FakePins(world)
    )
    return WingbayApp(service, theme_name=theme, demo=True)


async def settle(pilot: Pilot[int]) -> None:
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

    return run


def snap(snap_compare: SnapCompare, theme: str, size: str, keys: Iterable[str] = ()) -> bool:
    return snap_compare(make_app(theme), terminal_size=SIZES[size], run_before=after(*keys))


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES)
def test_grid(snap_compare: SnapCompare, theme: str, size: str) -> None:
    assert snap(snap_compare, theme, size, ["space", "down", "space"])


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES)
def test_review(snap_compare: SnapCompare, theme: str, size: str) -> None:
    assert snap(snap_compare, theme, size, ["a", "enter"])


@pytest.mark.parametrize("theme", THEMES)
def test_grid_upgrades_with_bulk_exclusions(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "large", ["2", "a"])


@pytest.mark.parametrize("theme", THEMES)
def test_grid_search_results(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "large", ["slash", *"atlas", "enter", "5"])


@pytest.mark.parametrize("theme", THEMES)
def test_uninstall_confirmation(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "small", ["3", "space", "minus", "enter"])


@pytest.mark.parametrize("theme", THEMES)
def test_help(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "small", ["question_mark"])


@pytest.mark.parametrize("theme", THEMES)
def test_grid_pinned(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "large", ["4"])


@pytest.mark.parametrize("theme", THEMES)
def test_pin_dialog(snap_compare: SnapCompare, theme: str) -> None:
    assert snap(snap_compare, theme, "small", ["p", "3"])
