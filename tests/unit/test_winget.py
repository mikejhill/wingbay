"""Running user-route items with winget.exe and relaying what it prints."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests.support import fake_winget
from tests.support.builders import item, package
from wingbay.backend.winget import (
    ConsoleLines,
    LogTail,
    OutputDecoder,
    ProcessTree,
    RunWatch,
    WingetRunner,
)
from wingbay.core.commands import WingetCommand
from wingbay.core.ports import Progress
from wingbay.models import Action, ItemStatus


class Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_console_lines_split_on_every_line_ending_and_keep_the_tail() -> None:
    console = ConsoleLines()

    assert console.feed(b"one\r\ntwo\rthree\nfo") == ["one", "two", "three"]
    assert console.flush() == ["fo"]
    assert console.flush() == []


def test_console_lines_drop_spinner_frames() -> None:
    console = ConsoleLines()

    assert console.feed(b"  - \r  \\ \r  | \r  / \rDone\n") == ["Done"]


def test_console_lines_thin_progress_bars_to_one_per_interval() -> None:
    clock = Clock()
    console = ConsoleLines(clock=clock, interval=2.0)

    first = console.feed(b"\xe2\x96\x88\xe2\x96\x92  1.00 MB / 2.00 MB\r")
    again = console.feed(b"\xe2\x96\x88\xe2\x96\x88  1.50 MB / 2.00 MB\r")
    clock.now = 3.0
    later = console.feed(b"\xe2\x96\x88\xe2\x96\x88  2.00 MB / 2.00 MB\r")

    assert first == ["1.00 MB / 2.00 MB"]
    assert again == []
    assert later == ["2.00 MB / 2.00 MB"]


def test_output_decoder_falls_back_when_bytes_are_not_utf8() -> None:
    assert OutputDecoder.decode("ok ✓".encode()) == "ok ✓"
    assert OutputDecoder.decode(b"Copyright \xa9 Contoso").startswith("Copyright ")


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        ("2026-01-01 00:00:00.000 <E> [CORE] Something broke", "log <E> [CORE] Something broke"),
        ("2026-01-01 00:00:00.000 <W> [CORE] Careful", "log <W> [CORE] Careful"),
        (
            "2026-01-01 00:00:00.000 <I> [CORE] Installer exit code: 0",
            "log <I> [CORE] Installer exit code: 0",
        ),
        ("2026-01-01 00:00:00.000 <I> [CLI ] Opening source", None),
        ("2026-01-01 00:00:00.000 <V> [CORE] Installer verbose detail", None),
        ("  certificate chain continuation", None),
    ],
)
def test_log_highlights_keep_errors_warnings_and_installer_steps(
    line: str, shown: str | None
) -> None:
    assert LogTail.highlight(line) == shown


def test_log_tail_reads_only_new_complete_lines(tmp_path: Path) -> None:
    path = tmp_path / "w.log"
    tail = LogTail(path)

    assert tail.read() == []  # not written yet
    path.write_text("2026-01-01 00:00:00.000 <E> [CORE] first\n2026-01-01 00:00", encoding="utf-8")
    assert tail.read() == ["log <E> [CORE] first"]
    with path.open("a", encoding="utf-8") as handle:
        handle.write(":01.000 <W> [CORE] second\n")
    assert tail.read() == ["log <W> [CORE] second"]
    assert tail.read() == []


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "0s"), (42.9, "42s"), (130, "2m10s"), (3780, "1h03m")],
)
def test_run_watch_formats_durations(seconds: float, text: str) -> None:
    assert RunWatch.format(seconds) == text


def test_run_watch_reports_how_long_each_phase_took() -> None:
    clock = Clock()
    watch = RunWatch(clock=clock)
    watch.begin()

    clock.now = 2.0
    first = watch.saw("Downloading https://example.invalid/a.zip")
    clock.now = 9.0
    same = watch.saw("Downloading more")
    clock.now = 12.0
    second = watch.saw("Starting package install...")

    assert first == ["(starting took 2s)"]
    assert same == []
    assert second == ["(downloading took 10s)"]
    assert watch.phase == "installer running"


def test_heartbeat_names_the_phase_elapsed_time_and_processes() -> None:
    clock = Clock()
    watch = RunWatch(clock=clock)
    watch.begin()
    watch.saw("Starting package install...")
    clock.now = 130.0

    beat = watch.heartbeat([("setup.exe", 42)])

    assert beat == (
        "… still installer running, 2m10s in this step, 2m10s in all; running: setup.exe (pid 42)"
    )
    assert watch.silent_for() == 0


def test_installer_code_comes_from_the_last_installer_line() -> None:
    lines = ["Installer failed with exit code: 1603", "noise", "exit code 5"]

    assert WingetRunner.installer_code(lines) == 1603
    assert WingetRunner.installer_code(["nothing here"]) is None


def test_result_maps_success_and_reboot() -> None:
    done = WingetRunner.result(1, 0, ["a", "b"], "w.log")
    reboot = WingetRunner.result(1, 0x8A150109, [], None)

    assert done.status is ItemStatus.SUCCEEDED
    assert done.output == "a\nb"
    assert done.winget_log == "w.log"
    assert reboot.status is ItemStatus.SUCCEEDED
    assert reboot.reboot_required


def test_result_prefers_the_installer_exit_code_on_failure() -> None:
    failed = WingetRunner.result(3, 0x8A150006, ["Installer failed with exit code: 1603"], None)

    assert failed.status is ItemStatus.FAILED
    assert failed.exit_code == 1603
    assert "installer exit code 1603" in failed.message


def test_descendants_of_a_missing_process_is_empty() -> None:
    assert ProcessTree.descendants(2**31 - 1) == []


def fake_runner(*, heartbeat: float = 60.0) -> WingetRunner:
    return WingetRunner([sys.executable, fake_winget.__file__], heartbeat=heartbeat, tick=0.05)


def test_runner_relays_output_and_succeeds(tmp_path: Path) -> None:
    events: list[Progress] = []
    log = str(tmp_path / "item.winget.log")
    planned = item(action=Action.INSTALL, pkg=package("Contoso.Widget"), target=None)

    result = fake_runner().run(planned, events.append, log)

    output = [event.output for event in events if event.output]
    assert result.status is ItemStatus.SUCCEEDED, result.message
    assert output[0] == "running with: --silent --disable-interactivity " + WingetCommand.join(
        ["--accept-source-agreements", "--accept-package-agreements", "--log", log]
    )
    assert "Successfully verified installer hash" in output
    assert "log <I> [CORE] Installer type: zip" in output
    assert any(line.startswith("(downloading took ") for line in output)
    assert output[-1].startswith("(winget finished after ")
    assert not any(line.strip() in {"-", "\\", "|", "/"} for line in output)
    assert "installer running" in [event.detail for event in events]
    assert result.winget_log == log


def test_runner_reports_the_installer_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_WINGET_MODE", "fail")

    result = fake_runner().run(item(pkg=package("Contoso.Widget")), lambda _event: None)

    assert result.status is ItemStatus.FAILED
    assert result.exit_code == 1603
    assert "installer exit code 1603" in result.message


def test_runner_sends_a_heartbeat_while_silent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_WINGET_MODE", "slow")
    events: list[Progress] = []

    fake_runner(heartbeat=0.2).run(item(pkg=package("Contoso.Widget")), events.append)

    assert any(event.output.startswith("… still installer running") for event in events)


def test_runner_without_winget_fails_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)

    result = WingetRunner().run(item(pkg=package("Contoso.Widget")), lambda _event: None)

    assert result.status is ItemStatus.FAILED
    assert "not found" in result.message


def test_runner_reports_a_start_failure(tmp_path: Path) -> None:
    runner = WingetRunner([str(tmp_path / "missing.exe")])

    result = runner.run(item(pkg=package("Contoso.Widget")), lambda _event: None)

    assert result.status is ItemStatus.FAILED
    assert result.message.startswith("cannot start winget")


def test_run_arguments_add_silent_flags_agreements_and_log() -> None:
    install = item(action=Action.INSTALL, pkg=package("Contoso.Widget"), target=None)
    remove = item(action=Action.UNINSTALL, pkg=package("Contoso.Widget"), target=None)

    assert WingetCommand.run_arguments(install, "x.log")[-5:] == [
        "--disable-interactivity",
        "--accept-source-agreements",
        "--accept-package-agreements",
        "--log",
        "x.log",
    ]
    assert "--silent" in WingetCommand.run_arguments(install)
    assert "--accept-package-agreements" not in WingetCommand.run_arguments(remove)
    assert "--log" not in WingetCommand.run_arguments(remove)
