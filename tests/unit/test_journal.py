"""Run logs on disk."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from tests.support.builders import item
from wingbay.planning import Plan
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
    assert journal.folder is not None
    return journal, Path(journal.folder)


def test_a_failed_item_log_explains_the_code_and_keeps_output(tmp_path: Path) -> None:
    failed = ItemResult(
        1, ItemStatus.FAILED, exit_code=1603, message="installer exit 1603", output="boom"
    )

    journal, folder = journal_run(tmp_path, failed)

    assert folder.name == "20260102-030405"
    assert [p.name for p in folder.iterdir()] == ["run.log"], "one file holds the whole run"
    assert journal.item_log(1) == str(folder / "run.log")
    log = (folder / "run.log").read_text(encoding="utf-8")
    assert "[1] winget command: winget upgrade --exact --id Contoso.Item1" in log
    assert re.search(r"^\d\d:\d\d:\d\d \[1\] Found Contoso\.Item1$", log, re.MULTILINE), (
        "output lines are timestamped and control characters stripped"
    )
    assert "code: 1603" in log
    assert "meaning: The installer hit a fatal error" in log
    assert "output:" not in log, "output already written line by line is not repeated"
    assert "[1] result: failed" in log
    assert "[1] detail: installer exit 1603" in log
    assert "finished (done: 0, failed: 1, skipped: 0)" in log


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


def test_an_item_skipped_before_it_started_says_why(tmp_path: Path) -> None:
    journal = FileJournal(tmp_path, now=NOW)
    journal.begin(Plan((item(1),)))

    journal.finished(item(1), ItemResult(1, ItemStatus.SKIPPED, message="cancelled before start"))

    log = (Path(journal.folder or "") / "run.log").read_text(encoding="utf-8")
    assert "[1] result: skipped" in log
    assert "[1] detail: cancelled before start" in log
    assert journal.item_log(1) is None


def test_the_installer_log_sits_next_to_the_run_log(tmp_path: Path) -> None:
    journal, folder = journal_run(tmp_path, ItemResult(1, ItemStatus.SUCCEEDED, exit_code=0))

    assert journal.installer_log(1) == str(folder / "001-Contoso.Item1.installer.log")
    assert journal.installer_log(2) is None


def test_runs_in_the_same_second_get_separate_folders(tmp_path: Path) -> None:
    first = FileJournal(tmp_path, now=NOW)
    second = FileJournal(tmp_path, now=NOW)

    assert first.folder != second.folder
    assert (second.folder or "").endswith("-1")


def test_only_the_newest_runs_are_kept(tmp_path: Path) -> None:
    for day in range(3, 8):
        (tmp_path / f"202601{day:02d}-000000").mkdir()
    (tmp_path / "notes").mkdir()

    journal = FileJournal(tmp_path, keep=3, now=NOW)
    journal.begin(Plan((item(1),)))
    journal.end(RunSummary(Plan((item(1),))))

    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == ["20260102-030405", "20260106-000000", "20260107-000000", "notes"], (
        "the current run always stays, plus the newest others; unknown folders stay"
    )


def test_an_unwritable_logs_folder_keeps_the_run_going(tmp_path: Path) -> None:
    blocker = tmp_path / "logs"
    blocker.write_text("a file, not a folder", encoding="utf-8")

    journal = FileJournal(blocker, now=NOW)
    journal.begin(Plan((item(1),)))
    journal.started(item(1), "winget upgrade")

    assert journal.folder is None
    assert journal.item_log(1) is None


def test_output_that_was_not_streamed_is_kept_with_the_result(tmp_path: Path) -> None:
    journal = FileJournal(tmp_path, now=NOW)
    planned = item(1)
    journal.begin(Plan((planned,)))
    journal.started(planned, "winget upgrade --exact --id Contoso.Item1")
    journal.finished(planned, ItemResult(1, ItemStatus.FAILED, exit_code=1603, output="boom"))

    log = Path(journal.item_log(1) or "").read_text(encoding="utf-8")
    assert re.search(r"\[1\] output:\n\S+ \[1\] boom\n", log)
