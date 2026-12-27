"""Failure reasons, log noise, quieter heartbeats, and programs running from portable folders."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import override

import pytest

from tests.support import builders
from tests.support.builders import ProgressLog
from wingbay.packages import Action, Package
from wingbay.planning import Plan, PlanItem
from wingbay.runs import (
    CancelToken,
    FileJournal,
    ItemRelay,
    ItemResult,
    ItemStatus,
    PortableProcesses,
    Progress,
    ProgressSink,
    RunOutcome,
)
from wingbay.runs.adapters.relay import FailureHints, RunWatch
from wingbay.runs.core.executor import Executor, RunningCheck
from wingbay.runs.core.models import Echo
from wingbay.runs.core.ports import NullJournal
from wingbay.shared import ExitCodes

PORTABLE = Package("Contoso.Relay", "Contoso Relay", "1.0", "2.0", "winget")


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Runner:
    def __init__(self) -> None:
        self.ran: list[int] = []

    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,  # noqa: ARG002 - protocol signature
        installer_log: str | None = None,  # noqa: ARG002 - protocol signature
        cancel: CancelToken | None = None,  # noqa: ARG002 - protocol signature
    ) -> ItemResult:
        self.ran.append(item.seq)
        return ItemResult(item.seq, ItemStatus.SUCCEEDED)


class Running:
    def __init__(self, names: dict[str, list[str]]) -> None:
        self.names = names

    def running(self, package_id: str) -> list[str]:
        return self.names.get(package_id, [])


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Installer failed with exit code: 0x8a150003 : Executing command failed", None),
        ("Installer failed with exit code: 0", None),
        ("Installer failed with exit code: 2", 2),
        ("Installer failed with exit code: 0x643", 0x643),
    ],
)
def test_winget_codes_and_zero_are_not_the_installers_code(line: str, expected: int | None) -> None:
    assert RunOutcome.installer_code([line]) == expected


def test_a_portable_access_denied_failure_says_the_old_install_may_be_incomplete() -> None:
    lines = [
        'remove_all: Access is denied.: "C:\\fake\\Contoso.Relay_source\\relay-1.0"',
        "Installer failed with exit code: 0x8a150003 : Executing command failed",
    ]

    result = RunOutcome.result(1, 0x8A150052, lines)

    assert "installer exit code" not in result.message
    assert "may be incomplete" in result.message
    assert result.exit_code == 0x8A150052


def test_an_installer_that_checked_running_programs_may_have_found_the_app_open() -> None:
    lines = [
        "Installer still running after 15s, waiting for setup.exe (PID 1), tasklist.exe (PID 2)",
        "Installer failed with exit code: 2",
    ]

    hint = FailureHints.of(2, lines)

    assert hint is not None
    assert "may still be open" in hint


def test_no_hint_without_evidence() -> None:
    assert FailureHints.of(2, ["Installer failed with exit code: 2"]) is None


@pytest.mark.parametrize(
    ("code", "words"),
    [
        (0x8A150011, "nothing was installed"),
        (0x8A150114, "does not allow WinGet to upgrade"),
        (0x8A150052, "may be incomplete"),
    ],
)
def test_run_failure_codes_are_explained(code: int, words: str) -> None:
    meaning = ExitCodes.explain(code)

    assert meaning is not None
    assert words in meaning
    assert "(" in ExitCodes.describe(code)


def test_winget_noise_reaches_the_item_log_only() -> None:
    events: list[Progress] = []
    relay = ItemRelay(1, events.append)

    relay.emit("WinGet error: WindowsPackageManager.dll!1: LogHr(7) tid(1) 80070490 Not found.")
    relay.emit("Successfully uninstalled")

    assert [e.echo for e in events] == [Echo.ITEM, Echo.ALL]
    assert relay.finish()[0] == "Successfully uninstalled"


def test_heartbeats_reach_the_logs_at_growing_gaps_and_when_processes_change() -> None:
    clock = Clock()
    watch = RunWatch(clock=clock)
    watch.begin()
    kept: list[float] = []
    for second in range(15, 241, 15):
        clock.now = float(second)
        if watch.beat([("setup.exe", 1)])[1]:
            kept.append(clock.now)
    clock.now = 250.0
    _line, changed = watch.beat([("setup.exe", 1), ("helper.exe", 2)])

    assert kept == [15.0, 45.0, 105.0, 225.0]
    assert changed


def test_the_journal_keeps_item_only_lines_out_of_the_run_log(tmp_path: Path) -> None:
    journal = FileJournal(tmp_path)
    plan = Plan((builders.item(1),))
    journal.begin(plan)
    journal.started(plan.items[0], "winget upgrade")

    journal.line(1, "noise", run=False)
    journal.line(1, "signal")

    folder = Path(journal.folder or "")
    run_log = (folder / "run.log").read_text(encoding="utf-8")
    item_log = Path(journal.item_log(1) or "").read_text(encoding="utf-8")
    assert "noise" not in run_log
    assert "signal" in run_log
    assert "noise" in item_log


def test_the_executor_routes_each_echo() -> None:
    lines: list[tuple[str, bool]] = []

    class Journal(NullJournal):
        @override
        def line(self, seq: int, text: str, *, run: bool = True) -> None:
            lines.append((text, run))

    shown = ProgressLog()
    sink = Executor._journaled(shown, Journal())
    for echo in Echo:
        sink(Progress(1, ItemStatus.RUNNING, output=echo.value, echo=echo))

    assert lines == [("all", True), ("item", False)]
    assert [e.output for e in shown.events] == ["all", "screen"]


def test_review_notes_a_portable_program_that_is_running() -> None:
    check = RunningCheck(Running({PORTABLE.id: ["relay.exe"]}))
    plan = Plan((builders.item(1, pkg=PORTABLE), builders.item(2, action=Action.INSTALL)))

    noted, warnings = check.noted(plan)

    assert noted.items[0].note == "relay.exe is running from its folder; close it first"
    assert noted.items[1].note is None
    assert len(warnings) == 1
    assert "Close relay.exe before the run" in warnings[0]


def test_a_step_whose_program_still_runs_is_skipped_and_nothing_is_ended() -> None:
    runner = Runner()
    executor = Executor(runner, processes=Running({PORTABLE.id: ["relay.exe"]}))
    plan = Plan((builders.item(1, pkg=PORTABLE), builders.item(2)))

    summary = executor.run(plan, ProgressLog(), CancelToken())

    assert runner.ran == [2]
    result = summary.results[1]
    assert result.status is ItemStatus.SKIPPED
    assert result.message.startswith("not run: close relay.exe first")


def test_installs_are_never_checked() -> None:
    install = builders.item(1, action=Action.INSTALL)

    assert RunningCheck(Running({"X": ["x.exe"]})).running(install) == []


def test_the_note_names_three_programs_and_keeps_an_earlier_note() -> None:
    step = replace(builders.item(pkg=PORTABLE), note="needs Contoso Base first")
    names = ["a.exe", "b.exe", "c.exe", "d.exe"]

    noted, warnings = RunningCheck(Running({PORTABLE.id: names})).noted(Plan((step,)))

    assert noted.items[0].note == (
        "needs Contoso Base first; a.exe, b.exe, c.exe are running from its folder; close it first"
    )
    assert warnings[0].startswith(
        "Close a.exe, b.exe, c.exe before the run: it runs from Contoso Relay's folder"
    )


def test_portable_processes_match_only_the_packages_own_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = tmp_path / "Contoso.Relay_Fake.Source" / "relay-1.0"
    other = tmp_path / "Contoso.Relay.Extra_Fake.Source"
    own.mkdir(parents=True)
    other.mkdir()
    images = [str(own / "relay.exe"), str(other / "extra.exe"), str(own / "relay.exe")]
    monkeypatch.setattr(PortableProcesses, "images", staticmethod(lambda: images))
    processes = PortableProcesses([tmp_path])

    assert processes.running("Contoso.Relay") == ["relay.exe"]
    assert processes.running("Fabrikam.Absent") == []
