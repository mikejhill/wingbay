"""The log screen's text: the item's run log lines, then WinGet's log and the installer's log."""

from __future__ import annotations

from pathlib import Path

from tests.support.builders import item
from wingbay.runs import ItemResult, ItemStatus
from wingbay.tui.screens.log import LogScreen


def lines_for(result: ItemResult | None, item_log: str | None = None) -> list[str]:
    return LogScreen(item(), result, item_log, None).lines()


def test_shows_the_winget_and_installer_logs_after_the_item_log(tmp_path: Path) -> None:
    item_log = tmp_path / "run.log"
    item_log.write_text(
        "09:00:00   [1] upgrade Contoso.Widget -> user\n"
        "09:00:00 [1] upgrade Contoso Widget\n"
        "09:00:01 [1] result: done\n"
        "09:00:02 [2] upgrade Fabrikam Editor\n",
        encoding="utf-8",
    )
    winget_log = tmp_path / "WinGet-1.log"
    winget_log.write_text("2026-01-01 00:00:00.000 <I> [CORE] Installer type: exe\n", "utf-8")
    installer_log = tmp_path / "001.installer.log"
    installer_log.write_text("copied 3 files\n", encoding="utf-8")
    result = ItemResult(
        1,
        ItemStatus.SUCCEEDED,
        winget_log=str(winget_log),
        installer_log=str(installer_log),
    )

    lines = lines_for(result, str(item_log))

    assert lines[:2] == ["09:00:00 upgrade Contoso Widget", "09:00:01 result: done"]
    assert not any("Fabrikam" in line for line in lines), "another item's lines stay out"
    winget = lines.index("--- WinGet Log ---")
    installer = lines.index("--- Installer Log ---")
    assert lines[winget + 1] == str(winget_log)
    assert "Installer type: exe" in lines[winget + 2]
    assert lines[installer + 1 :] == [str(installer_log), "copied 3 files"]


def test_says_when_no_winget_log_was_found_and_skips_a_missing_installer_log(
    tmp_path: Path,
) -> None:
    result = ItemResult(
        1, ItemStatus.FAILED, message="boom", installer_log=str(tmp_path / "absent.log")
    )

    lines = lines_for(result)

    assert "Detail: boom" in lines
    assert lines[-1] == "(No WinGet log was found for this item.)"
    assert "--- Installer Log ---" not in lines


def test_items_that_did_not_run_show_no_log_sections() -> None:
    assert lines_for(None) == ["Not run."]
    skipped = lines_for(ItemResult(1, ItemStatus.SKIPPED, message="cancelled before start"))
    assert "--- WinGet Log ---" not in skipped
