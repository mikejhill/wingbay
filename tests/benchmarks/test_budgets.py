"""Performance budgets (UX-01, UX-10). Run with ``uv run poe bench``.

Each budget is the median of several runs, so one slow scheduler tick does
not fail the suite. The numbers are printed for the record.
"""

from __future__ import annotations

import contextlib
import statistics
import time

import pytest
from pytest_benchmark.fixture import BenchmarkFixture
from textual.pilot import Pilot
from textual.widgets import DataTable, Input
from textual.worker import WorkerCancelled

from wingbay.backend.fake import FakeBrokerGateway, FakeCatalog, FakeRunner, FakeWorld
from wingbay.core.service import PackageService
from wingbay.tui.app import WingbayApp
from wingbay.tui.model import GridState, TypeFilter
from wingbay.tui.screens.main import MainScreen

pytestmark = pytest.mark.benchmark

FIRST_FRAME_MS = 300
RENDER_300_MS = 150
FILTER_KEY_MS = 50
ROWS = 300
RUNS = 5


def make_app(count: int = ROWS) -> WingbayApp:
    world = FakeWorld.generate(count)
    service = PackageService(FakeCatalog(world), FakeRunner(world), FakeBrokerGateway(world))
    return WingbayApp(service, demo=True)


async def settle(pilot: Pilot[int]) -> None:
    for _ in range(2):
        with contextlib.suppress(WorkerCancelled):
            await pilot.app.workers.wait_for_complete()
        await pilot.pause()


def main_screen(app: WingbayApp) -> MainScreen:
    return next(s for s in app.screen_stack if isinstance(s, MainScreen))


def report(name: str, samples: list[float], budget: float) -> float:
    median = statistics.median(samples)
    print(f"{name}: median {median:.1f} ms, max {max(samples):.1f} ms, budget {budget} ms")  # noqa: T201 - the measurements are for the test log
    return median


async def test_first_frame_under_300_ms() -> None:
    samples: list[float] = []
    for _ in range(RUNS):
        app = make_app()
        start = time.perf_counter()
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            samples.append((time.perf_counter() - start) * 1000)
            await settle(pilot)

    assert report("first frame", samples, FIRST_FRAME_MS) < FIRST_FRAME_MS


async def test_rendering_300_rows_under_150_ms() -> None:
    samples: list[float] = []
    app = make_app()
    async with app.run_test(size=(120, 36)) as pilot:
        await settle(pilot)
        screen = main_screen(app)
        assert screen.state.type is TypeFilter.INSTALLED
        assert len(screen.state.visible()) == ROWS
        for _ in range(RUNS):
            start = time.perf_counter()
            screen._show_rows(rebuild=True)
            await pilot.pause()
            samples.append((time.perf_counter() - start) * 1000)

    assert report("render 300 rows", samples, RENDER_300_MS) < RENDER_300_MS


async def test_filter_keystroke_under_50_ms_at_300_rows() -> None:
    """Time each keystroke's work: from the filter text changing until the app is idle.

    Pilot's own key delivery adds tens of milliseconds of harness overhead, so
    the text is set directly, which fires the same ``Input.Changed`` handler.
    """
    samples: list[float] = []
    app = make_app()
    async with app.run_test(size=(120, 36)) as pilot:
        await settle(pilot)
        await pilot.press("slash")
        screen = main_screen(app)
        filter_box = screen.query_one("#filter", Input)
        for length in range(1, len("contoso") + 1):
            start = time.perf_counter()
            filter_box.value = "contoso"[:length]
            await pilot.pause()
            samples.append((time.perf_counter() - start) * 1000)
        table = screen.query_one("#grid", DataTable)
        assert 0 < table.row_count < ROWS

    assert report("filter keystroke", samples, FILTER_KEY_MS) < FILTER_KEY_MS


def test_filter_model_at_300_rows(benchmark: BenchmarkFixture) -> None:
    world = FakeWorld.generate(ROWS)
    state = GridState()
    state.replace_installed([e.package for e in world.installed.values()])
    state.query = "fabrikam"

    visible = benchmark(state.visible)

    assert 0 < len(visible) < ROWS
