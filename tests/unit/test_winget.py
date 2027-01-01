"""Running user-route items with winget.exe and relaying what it prints."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.support import fake_winget
from tests.support.builders import item, package
from wingbay.packages import Action
from wingbay.planning import WingetCommand
from wingbay.runs import (
    CancelToken,
    DiagnosticTail,
    ItemRelay,
    ItemStatus,
    ProcessTree,
    Progress,
    RunOutcome,
    WingetLogs,
    WingetRunner,
)
from wingbay.runs.adapters.relay import ConsoleLines, LogTail, RunWatch
from wingbay.runs.core.models import Echo
from wingbay.shared import CommandLine, Duration, OutputDecoder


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
        ("2026-01-01 00:00:00.000 <E> [CORE] Something broke", "WinGet error: Something broke"),
        ("2026-01-01 00:00:00.000 <W> [CORE] Careful", "WinGet warning: Careful"),
        (
            "2026-01-01 00:00:00.000 <I> [CORE] Installer exit code: 0",
            "WinGet log: Installer exit code: 0",
        ),
        ("2026-01-01 00:00:00.000 <I> [CLI ] Opening source", None),
        ("2026-01-01 00:00:00.000 <I> [CLI ] Installer hash verified", None),
        ("2026-01-01 00:00:00.000 <I> [REPO] Reading MSI UpgradeCodes", None),
        ("2026-01-01 00:00:00.000 <I> [CORE] Started applying motw to C:\\installer.exe", None),
        ("2026-01-01 00:00:00.000 <I> [CLI ] Installer args: /quiet", None),
        ("2026-01-01 00:00:00.000 [REPO] Attempting to open pinning database: C:\\p.db", None),
        (
            "2026-01-01 00:00:00.000 [CORE] Installer exit code: 0",
            "WinGet log: Installer exit code: 0",
        ),
        ("2026-01-01 00:00:00.000 [CORE] Downloading to path: C:\\Temp\\a.exe", None),
        ("2026-01-01 00:00:00.000 [CORE] WinINet downloading from url: https://x.invalid/a", None),
        ("2026-01-01 00:00:00.000 [CORE] Download hash: c478cf8e", None),
        ("2026-01-01 00:00:00.000 [CLI ] Generated temp download path: C:\\Temp\\a", None),
        ("2026-01-01 00:00:00.000 [CORE] Installer download headers:", None),
        ("2026-01-01 00:00:00.000 [CORE] Started trust validation of msix at: C:\\a.msix", None),
        ("2026-01-01 00:00:00.000 [CORE] Result for trust info validation of the msix: 0", None),
        (
            "2026-01-01 00:00:00.000 <E> [CORE] Download hash: mismatch",
            "WinGet error: Download hash: mismatch",
        ),
        ("2026-01-01 00:00:00.000 [CORE] Default proxy is not set", None),
        ("2026-01-01 00:00:00.000 <I> [CORE] Package: Microsoft.DesktopAppInstaller v1", None),
        ("2026-01-01 00:00:00.000 <I> [CORE] Command line Args: winget install x", None),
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
    assert tail.read() == ["WinGet error: first"]
    with path.open("a", encoding="utf-8") as handle:
        handle.write(":01.000 <W> [CORE] second\n")
    assert tail.read() == ["WinGet warning: second"]
    assert tail.read() == []


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "0s"), (42.9, "42s"), (130, "2m10s"), (3780, "1h03m")],
)
def test_durations_are_written_the_short_way(seconds: float, text: str) -> None:
    assert Duration.text(seconds) == text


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

    assert first == [], "starting is not worth a line"
    assert same == []
    assert second == ["Download took 10s"]
    assert watch.phase == "Installer running"


def test_heartbeat_names_the_phase_elapsed_time_and_processes() -> None:
    clock = Clock()
    watch = RunWatch(clock=clock)
    watch.begin()
    watch.saw("Starting package install...")
    clock.now = 130.0

    beat = watch.heartbeat([("setup.exe", 42)])

    assert beat == "Installer still running (2m10s): setup.exe"
    assert watch.silent_for() == 0


def test_installer_code_comes_from_the_last_installer_line() -> None:
    lines = ["Installer failed with exit code: 1603", "noise", "exit code 5"]

    assert RunOutcome.installer_code(lines) == 1603
    assert RunOutcome.installer_code(["nothing here"]) is None


def test_result_maps_success_and_reboot() -> None:
    done = RunOutcome.result(1, 0, ["a", "b"], winget_log="w.log", installer_log="i.log")
    reboot = RunOutcome.result(1, 0x8A150109, [])
    told = RunOutcome.result(1, 0, [], reboot=True)

    assert done.status is ItemStatus.SUCCEEDED
    assert done.output == "a\nb"
    assert done.winget_log == "w.log"
    assert done.installer_log == "i.log"
    assert reboot.status is ItemStatus.SUCCEEDED
    assert reboot.reboot_required
    assert told.reboot_required


def test_result_prefers_the_installer_exit_code_on_failure() -> None:
    failed = RunOutcome.result(3, 0x8A150006, ["Installer failed with exit code: 1603"])

    assert failed.status is ItemStatus.FAILED
    assert failed.exit_code == 1603
    assert "installer exit code 1603" in failed.message


def test_descendants_of_a_missing_process_is_empty() -> None:
    assert ProcessTree.descendants(2**31 - 1) == []


@pytest.fixture
def diag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder the fake winget writes its diagnostic logs to."""
    folder = tmp_path / "DiagOutputDir"
    folder.mkdir()
    monkeypatch.setenv("FAKE_WINGET_DIAG", str(folder))
    return folder


def fake_runner(diag: Path, *, heartbeat: float = 60.0) -> WingetRunner:
    return WingetRunner(
        [sys.executable, fake_winget.__file__],
        heartbeat=heartbeat,
        tick=0.05,
        logs=WingetLogs(diag),
    )


def test_runner_relays_output_and_succeeds(tmp_path: Path, diag: Path) -> None:
    events: list[Progress] = []
    log = str(tmp_path / "item.installer.log")
    planned = item(action=Action.INSTALL, pkg=package("Contoso.Widget"), target=None)

    result = fake_runner(diag).run(planned, events.append, log)

    output = [event.output for event in events if event.output]
    assert result.status is ItemStatus.SUCCEEDED, result.message
    assert output[0] == "Running with: --silent --disable-interactivity " + CommandLine.join(
        ["--accept-source-agreements", "--accept-package-agreements", "--log", log]
    )
    assert "Successfully verified installer hash" in output
    assert "WinGet log: Installer type: zip" in output
    assert any(line.startswith("Download took ") for line in output)
    assert output[-1].startswith("WinGet finished in ")
    assert not any(line.strip() in {"-", "\\", "|", "/"} for line in output)
    assert "Installer running" in [event.detail for event in events]
    assert result.installer_log == log
    assert result.winget_log is not None
    assert Path(result.winget_log).parent == diag


def test_runner_reports_the_installer_failure(monkeypatch: pytest.MonkeyPatch, diag: Path) -> None:
    monkeypatch.setenv("FAKE_WINGET_MODE", "fail")

    result = fake_runner(diag).run(item(pkg=package("Contoso.Widget")), lambda _event: None)

    assert result.status is ItemStatus.FAILED
    assert result.exit_code == 1603
    assert "installer exit code 1603" in result.message


def test_runner_sends_a_heartbeat_while_silent(monkeypatch: pytest.MonkeyPatch, diag: Path) -> None:
    monkeypatch.setenv("FAKE_WINGET_MODE", "slow")
    events: list[Progress] = []

    fake_runner(diag, heartbeat=0.2).run(item(pkg=package("Contoso.Widget")), events.append)

    assert any(event.output.startswith("Installer still running (") for event in events)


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


def write_log(folder: Path, name: str, command: str) -> Path:
    path = folder / name
    path.write_text(
        f"2026-01-01 00:00:00.000 <I> [CORE] WinGet, version [1.0]\n"
        f"2026-01-01 00:00:00.000 <I> [CORE] Command line Args: C:\\winget.exe {command}\n"
        "2026-01-01 00:00:00.001 <E> [CORE] trouble\n",
        encoding="utf-8",
    )
    return path


def test_logs_find_the_item_log_by_its_command_line(tmp_path: Path) -> None:
    logs = WingetLogs(tmp_path)
    write_log(tmp_path, "WinGet-1.log", "upgrade --exact --id Contoso.WidgetPro --source winget")
    wanted = write_log(tmp_path, "WinGet-2.log", "upgrade --exact --id Contoso.Widget --silent")
    write_log(tmp_path, "WinGet-3.log", "list")
    upgrade = item(pkg=package("Contoso.Widget"))

    assert logs.find(WingetLogs.marker(upgrade), since=0.0) == wanted
    assert logs.find(WingetLogs.marker_for("uninstall", "Contoso.Widget"), since=0.0) is None


def test_logs_find_an_elevated_run_in_the_temporary_folder(tmp_path: Path) -> None:
    diag, elevated = tmp_path / "diag", tmp_path / "elevated"
    diag.mkdir()
    elevated.mkdir()
    write_log(diag, "WinGet-1.log", "list")
    wanted = write_log(elevated, "WinGet-2.log", "upgrade --exact --id Contoso.Widget")

    found = WingetLogs(diag, elevated).find(WingetLogs.marker_for("upgrade", "Contoso.Widget"), 0.0)

    assert found == wanted


def test_logs_ignore_files_older_than_the_item(tmp_path: Path) -> None:
    path = write_log(tmp_path, "WinGet-1.log", "upgrade --exact --id Contoso.Widget")
    since = path.stat().st_mtime + 60

    assert (
        WingetLogs(tmp_path).find(WingetLogs.marker_for("upgrade", "Contoso.Widget"), since) is None
    )


def test_logs_in_a_missing_folder_find_nothing(tmp_path: Path) -> None:
    missing = WingetLogs(tmp_path / "absent")

    assert missing.find(WingetLogs.marker_for("upgrade", "Contoso.Widget"), 0.0) is None


def test_default_logs_live_in_the_packaged_winget_diag_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    folder = WingetLogs.default().folder

    assert folder == tmp_path / "Packages" / "Microsoft.DesktopAppInstaller_8wekyb3d8bbwe" / (
        "LocalState/DiagOutputDir"
    )


def test_diagnostic_tail_waits_for_the_log_then_follows_it(tmp_path: Path) -> None:
    tail = DiagnosticTail(WingetLogs(tmp_path), WingetLogs.marker_for("install", "A.B"), 0.0)

    assert tail.read() == []
    assert tail.path is None
    path = write_log(tmp_path, "WinGet-1.log", "install --exact --id A.B")

    assert tail.read() == ["WinGet error: trouble"]
    assert tail.path == path


def test_relay_without_a_tail_still_times_phases_and_finishes() -> None:
    events: list[Progress] = []
    clock = Clock()
    relay = ItemRelay(
        1, events.append, heartbeat=5.0, clock=clock, processes=lambda: [("a.exe", 9)]
    )

    relay.feed(b"Downloading x\r\npart")
    clock.now = 6.0
    relay.poll()
    lines = relay.finish()

    assert relay.log_path is None
    assert lines[0] == "Downloading x"
    assert "part" in lines
    assert any(line.startswith("Still downloading") and line.endswith(": a.exe") for line in lines)
    assert lines[-1] == "WinGet finished in 6s"
    assert "Downloading" in [event.detail for event in events]


def test_heartbeat_names_each_program_once_and_skips_winget_itself() -> None:
    clock = Clock()
    watch = RunWatch(clock=clock)
    watch.begin()
    clock.now = 11.0
    watch.saw("Starting package install...")
    clock.now = 86.0

    own = [("winget.exe", 1), ("conhost.exe", 2)]
    updaters = [("updater.exe", 4), ("updater.exe", 5)]

    assert watch.heartbeat(own) == "Installer still running (1m15s)"
    assert watch.heartbeat([*own, ("setup.exe", 3), *updaters]) == (
        "Installer still running (1m15s): setup.exe, updater.exe x2"
    )
    assert watch.heartbeat([(f"{n}.exe", n) for n in range(6)]) == (
        "Installer still running (1m15s): 0.exe, 1.exe, 2.exe, 3.exe, and 2 more"
    )


def test_interrupting_ends_winget_but_says_the_installer_may_finish(
    monkeypatch: pytest.MonkeyPatch, diag: Path
) -> None:
    monkeypatch.setenv("FAKE_WINGET_MODE", "hang")
    cancel = CancelToken()

    def stop_once_installing(event: Progress) -> None:
        if event.output.startswith("Starting package install"):
            cancel.interrupt()

    started = time.monotonic()
    result = fake_runner(diag).run(
        item(pkg=package("Contoso.Widget")), stop_once_installing, None, cancel
    )

    assert time.monotonic() - started < 20, "the hung command was ended"
    assert result.status is ItemStatus.FAILED
    assert result.message == ("interrupted; the installer had already started and may still finish")


def test_a_program_started_as_winget_stopped_may_finish(tmp_path: Path) -> None:
    log = tmp_path / "WinGet-1.log"
    header = "2026-01-01 00:00:00.000 <I> [CORE] Command line Args: winget.exe upgrade --exact "
    log.write_text(header + "--id Contoso.Widget\n", encoding="utf-8")
    tail = DiagnosticTail(
        WingetLogs(tmp_path), WingetLogs.marker_for("upgrade", "Contoso.Widget"), 0
    )
    relay = ItemRelay(1, lambda _event: None, tail=tail)
    relay.poll()
    with log.open("a", encoding="utf-8") as handle:
        handle.write("2026-01-01 00:00:01.000 <I> [CLI ] Starting: 'setup.exe' with arguments ''\n")

    result = relay.interrupted()

    assert result.message == "interrupted; the installer had already started and may still finish"


def test_quitting_at_once_leaves_no_winget_behind(
    monkeypatch: pytest.MonkeyPatch, diag: Path
) -> None:
    monkeypatch.setenv("FAKE_WINGET_MODE", "hang")
    killed: list[subprocess.Popen[bytes]] = []
    kill = subprocess.Popen.kill

    def record(process: subprocess.Popen[bytes]) -> None:
        killed.append(process)
        kill(process)

    def quit_once_installing(event: Progress) -> None:
        if event.output.startswith("Starting package install"):
            raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "kill", record)
    with pytest.raises(KeyboardInterrupt):
        fake_runner(diag).run(item(pkg=package("Contoso.Widget")), quit_once_installing)

    assert killed[0].wait(timeout=20) != 0


def test_interrupting_before_the_installer_says_so() -> None:
    relay = ItemRelay(1, lambda _event: None)
    relay.feed(b"Downloading x\r\n")

    assert relay.interrupted().message == "interrupted; the installer had not started"


def test_the_license_notice_goes_to_the_run_log_only() -> None:
    events: list[Progress] = []
    relay = ItemRelay(1, events.append)

    relay.feed(
        b"This application is licensed to you by its owner.\r\n"
        b"Microsoft is not responsible for, nor does it grant any licenses to, others.\r\n"
        b"Found Contoso Tool\r\n"
    )

    assert [event.echo for event in events] == [Echo.LOG, Echo.LOG, Echo.ALL]
