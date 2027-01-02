"""Run logs on disk."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from tests.support.builders import item
from wingbay.planning import Plan, Route, RouteDecision, RouteReason
from wingbay.runs import FileJournal, ItemResult, ItemStatus, RunLog, RunSummary

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def journal_run(logs: Path, result: ItemResult) -> tuple[FileJournal, Path]:
    journal = FileJournal(logs, now=NOW)
    planned = item(1)
    plan = Plan((planned,))
    journal.begin(plan)
    journal.started(planned, "winget upgrade --exact --id Contoso.Item1")
    journal.line(1, "Found Contoso.Item1\x1b[31m")
    journal.finished(planned, result)
    summary = RunSummary(plan)
    summary.results[1] = result
    journal.end(summary)
    assert journal.path is not None
    return journal, Path(journal.path)


def test_a_failed_item_log_explains_the_code_and_keeps_output(tmp_path: Path) -> None:
    failed = ItemResult(
        1, ItemStatus.FAILED, exit_code=1603, message="installer exit 1603", output="boom"
    )

    journal, path = journal_run(tmp_path, failed)

    assert [p.name for p in tmp_path.iterdir()] == ["20260102-030405.log"], "one file, no folder"
    assert journal.item_log(1) == str(path)
    log = path.read_text(encoding="utf-8")
    assert "Wingbay run: 1 step\n" in log
    assert "[1 Item1] Command: winget upgrade --exact --id Contoso.Item1" in log
    assert re.search(r"^\d\d:\d\d:\d\d \[1 Item1\] Found Contoso\.Item1$", log, re.MULTILINE), (
        "output lines are timestamped and control characters stripped"
    )
    assert "Code: 1603" in log
    assert "Meaning: The installer hit a fatal error" in log
    assert "Output:" not in log, "output already written line by line is not repeated"
    assert "[1 Item1] Result: Failed" in log
    assert "[1 Item1] Detail: installer exit 1603" in log
    assert "Run finished: 0 done, 1 failed, 0 skipped" in log


def test_each_item_reads_back_only_its_own_lines(tmp_path: Path) -> None:
    journal = FileJournal(tmp_path, now=NOW)
    plan = Plan((item(1), item(11)))
    journal.begin(plan)
    for planned in plan.items:
        journal.started(planned, "winget upgrade")
        journal.line(planned.seq, f"first {planned.seq}\n[1] second {planned.seq}")
    log = Path(journal.item_log(11) or "").read_text(encoding="utf-8")

    lines = [line.split(" ", 1)[1] for line in RunLog.item_lines(log, 11)]

    assert lines[-2:] == ["first 11", "[1] second 11"], (
        "text that looks like a mark changes nothing"
    )
    assert RunLog.item_lines(log, 2) == []


def test_a_log_from_an_older_version_still_reads_back() -> None:
    log = "09:00:00 [2] Found Contoso Tool\n09:00:01 [12] [x] other\n"

    assert RunLog.item_lines(log, 2) == ["09:00:00 Found Contoso Tool"]
    assert RunLog.item_lines(log, 12) == ["09:00:01 [x] other"]


def test_a_mark_stays_whole_whatever_the_name() -> None:
    (line,) = RunLog.mark(3, "Contoso [Beta]\nTool " + "x" * 80, "Found")

    assert line.startswith("[3 Contoso (Beta) Tool xxx")
    assert len(line) < 60, "a long name is cut"
    assert RunLog.item_lines(f"09:00:00 {line}", 3) == ["09:00:00 Found"]


def test_an_item_skipped_before_it_started_says_why(tmp_path: Path) -> None:
    journal = FileJournal(tmp_path, now=NOW)
    journal.begin(Plan((item(1),)))

    journal.finished(item(1), ItemResult(1, ItemStatus.SKIPPED, message="cancelled before start"))

    log = Path(journal.path or "").read_text(encoding="utf-8")
    assert "[1 Item1] Result: Skipped" in log
    assert "[1 Item1] Detail: cancelled before start" in log
    assert journal.item_log(1) is None


def test_the_installer_log_sits_next_to_the_run_log(tmp_path: Path) -> None:
    journal, path = journal_run(tmp_path, ItemResult(1, ItemStatus.SUCCEEDED, exit_code=0))

    assert journal.installer_log(1) == str(
        path.with_name("20260102-030405.001-Contoso.Item1.installer.log")
    )
    assert journal.installer_log(2) is None


def test_runs_in_the_same_second_get_separate_files(tmp_path: Path) -> None:
    for _ in range(2):
        FileJournal(tmp_path, now=NOW).begin(Plan((item(1),)))

    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["20260102-030405-1.log", "20260102-030405.log"]


def test_only_the_newest_runs_are_kept(tmp_path: Path) -> None:
    for day in (3, 4, 6):
        (tmp_path / f"202601{day:02d}-000000").mkdir()
        (tmp_path / f"202601{day:02d}-000000" / "run.log").touch()
    for name in ("20260105-000000", "20260107-000000"):
        (tmp_path / f"{name}.log").touch()
        (tmp_path / f"{name}.001-Contoso.Item1.installer.log").touch()
    (tmp_path / "demo").mkdir()
    (tmp_path / "wingbay.log").touch()

    journal = FileJournal(tmp_path, keep=3, now=NOW)
    journal.begin(Plan((item(1),)))
    journal.end(RunSummary(Plan((item(1),))))

    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == [
        "20260102-030405.log",
        "20260106-000000",
        "20260107-000000.001-Contoso.Item1.installer.log",
        "20260107-000000.log",
        "demo",
        "wingbay.log",
    ], "the current run and the newest others stay, older versions' folders too; the rest is kept"


def test_an_unwritable_logs_folder_keeps_the_run_going(tmp_path: Path) -> None:
    blocker = tmp_path / "logs"
    blocker.write_text("a file, not a folder", encoding="utf-8")

    journal = FileJournal(blocker, now=NOW)
    journal.begin(Plan((item(1),)))
    journal.started(item(1), "winget upgrade")

    assert journal.path is None
    assert journal.item_log(1) is None


def test_output_that_was_not_streamed_is_kept_with_the_result(tmp_path: Path) -> None:
    journal = FileJournal(tmp_path, now=NOW)
    planned = item(1)
    journal.begin(Plan((planned,)))
    journal.started(planned, "winget upgrade --exact --id Contoso.Item1")
    journal.finished(planned, ItemResult(1, ItemStatus.FAILED, exit_code=1603, output="boom"))

    log = Path(journal.item_log(1) or "").read_text(encoding="utf-8")
    assert re.search(r"\[1 Item1\] Output:\n\S+ \[1 Item1\] boom\n", log)


def test_a_blocked_step_does_not_claim_to_run(tmp_path: Path) -> None:
    decision = RouteDecision(Route.USER, RouteReason.NO_INSTALLER, blocked=True)
    planned = replace(item(1), decision=decision)
    journal = FileJournal(tmp_path, now=NOW)
    journal.begin(Plan((planned,)))
    journal.started(planned, "winget upgrade")

    log = Path(journal.item_log(1) or "").read_text(encoding="utf-8")
    assert "[1 Item1] Not run: no installer applies to this PC" in log
    assert "Runs as" not in log
