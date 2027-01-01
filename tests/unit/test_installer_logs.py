"""Installer logs: finding them, reading why an installer failed, and exit codes (ADR-0021)."""

from __future__ import annotations

import os
from pathlib import Path

from wingbay.planning import Plan
from wingbay.runs import FileJournal, InstallerLog, RunOutcome
from wingbay.shared import ExitCodes

PAD = " " * 26
INNO_IN_USE = "\n".join([
    "2026-01-01 10:00:00.000   Log opened. (Time zone: UTC)",
    "2026-01-01 10:00:01.000   Defaulting to Cancel for suppressed message box (Retry/Cancel):",
    f"{PAD}The following process(es) use Contoso Tools:",
    PAD,
    f"{PAD}worker.exe (PID 1201)",
    f"{PAD}helper.exe (PID 1202)",
    PAD,
    f"{PAD}Please terminate those processes and retry.",
    "2026-01-01 10:00:01.001   Failed to proceed to next wizard page; aborting.",
    "2026-01-01 10:00:01.002   Log closed.",
])  # fmt: skip

INNO_OTHER = "\n".join([
    "2026-01-01 10:00:01.000   Defaulting to OK for suppressed message box (OK):",
    f"{PAD}Setup cannot continue: the disk is full.",
    "2026-01-01 10:00:01.002   Log closed.",
])  # fmt: skip

MSI = "MSI (s) (1C:84) [10:00:01:000]: "
MSI_FAILED = "\n".join([
    "=== Logging started: 1/1/2026  10:00:00 ===",
    f"{MSI}RESTART MANAGER: Detected that application with id 4242, friendly name"
    " 'Contoso Viewer', of type RmMainWindow and status 1 holds file[s] in use.",
    f"{MSI}Product: Contoso Viewer -- Error 1730. You must be an Administrator to remove"
    " this application.",
    f"{MSI}MainEngineThread is returning 1603",
])  # fmt: skip


def write(tmp_path: Path, name: str, text: str, encoding: str = "utf-8-sig") -> str:
    path = tmp_path / name
    path.write_bytes(text.replace("\n", "\r\n").encode(encoding))
    return str(path)


def test_an_inno_log_names_the_programs_that_must_close(tmp_path: Path) -> None:
    path = write(tmp_path, "inno.log", INNO_IN_USE)

    assert InstallerLog.reason(path) == (
        "programs using Contoso Tools must close first: "
        "worker.exe (PID 1201), helper.exe (PID 1202)"
    )


def test_an_inno_log_gives_any_other_suppressed_message(tmp_path: Path) -> None:
    path = write(tmp_path, "inno.log", INNO_OTHER)

    assert InstallerLog.reason(path) == "Setup cannot continue: the disk is full."


def test_a_utf16_msi_log_gives_the_error_and_what_held_files(tmp_path: Path) -> None:
    path = write(tmp_path, "msi.log", MSI_FAILED, encoding="utf-16")

    assert InstallerLog.reason(path) == (
        "Error 1730. You must be an Administrator to remove this application.; "
        "files in use by Contoso Viewer"
    )


def test_a_log_without_a_reason_says_nothing(tmp_path: Path) -> None:
    path = write(tmp_path, "empty.log", "=== Logging started ===\n")

    assert InstallerLog.reason(path) is None
    assert InstallerLog.reason(None) is None
    assert InstallerLog.reason(str(tmp_path / "missing.log")) is None


def test_find_picks_the_newest_log_for_the_package_since_the_step_began(tmp_path: Path) -> None:
    old = tmp_path / "Contoso.Tools.1.0-26-01-01-09-00-00.log"
    new = tmp_path / "Contoso.Tools.1.1-26-01-01-10-00-00.log"
    other = tmp_path / "Contoso.ToolsPro.1.1-26-01-01-10-00-00.log"
    for path, mtime in ((old, 1_000.0), (new, 2_000.0), (other, 2_100.0)):
        path.write_text("x", encoding="utf-8")
        os.utime(path, (mtime, mtime))

    assert InstallerLog.find("Contoso.Tools", 1_500.0, tmp_path) == str(new)
    assert InstallerLog.find("Contoso.Tools", 3_000.0, tmp_path) is None


def test_a_failed_result_carries_the_installer_reason(tmp_path: Path) -> None:
    path = write(tmp_path, "inno.log", INNO_IN_USE)

    result = RunOutcome.result(
        4, 0x8A150006, ["Installer failed with exit code: 1"], installer_log=path
    )

    assert result.message == (
        "winget exited with 0x8A150006; installer exit code 1; the installer says: programs "
        "using Contoso Tools must close first: worker.exe (PID 1201), helper.exe (PID 1202)"
    )


def test_an_uninstall_phase_failure_shows_the_inner_code() -> None:
    result = RunOutcome.result(1, 0x8A150030, ["Uninstall failed with exit code: 1618"])

    assert result.exit_code == 1618
    assert result.message == (
        "winget exited with 0x8A150030 (uninstall failed); installer exit code 1618 "
        "(another installation is in progress)"
    )


def test_small_negative_exit_codes_read_as_signed() -> None:
    assert ExitCodes.describe(4294967291) == "-5 (0xFFFFFFFB)"
    assert ExitCodes.describe(-5) == "-5 (0xFFFFFFFB)"
    assert ExitCodes.describe(0x8A150006) == "0x8A150006"
    assert ExitCodes.describe(1) == "1"


def test_the_journal_copies_an_installer_log_beside_the_run_log(tmp_path: Path) -> None:
    from tests.support.builders import item  # noqa: PLC0415 - test helper

    source = write(tmp_path, "elsewhere.log", INNO_IN_USE)
    journal = FileJournal(tmp_path / "logs")
    journal.begin(Plan((item(3),)))
    journal.started(item(3), "winget upgrade")

    kept = journal.keep_installer_log(3, source)

    assert kept == journal.installer_log(3)
    assert Path(kept).read_bytes() == Path(source).read_bytes()


def test_the_journal_keeps_the_original_path_when_it_cannot_copy(tmp_path: Path) -> None:
    from tests.support.builders import item  # noqa: PLC0415 - test helper

    journal = FileJournal(tmp_path / "logs")
    journal.begin(Plan((item(3),)))
    journal.started(item(3), "winget upgrade")
    missing = str(tmp_path / "missing.log")

    assert journal.keep_installer_log(3, missing) == missing
