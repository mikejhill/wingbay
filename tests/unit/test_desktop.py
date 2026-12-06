"""Desktop helpers the TUI uses for the clipboard and folders."""

from __future__ import annotations

from pathlib import Path

from wingbay.tui.desktop import Desktop


def test_open_folder_refuses_a_missing_folder(tmp_path: Path) -> None:
    assert not Desktop().open_folder(str(tmp_path / "missing"))


def test_open_folder_refuses_a_file(tmp_path: Path) -> None:
    file = tmp_path / "run.log"
    file.write_text("", encoding="utf-8")

    assert not Desktop().open_folder(str(file))
