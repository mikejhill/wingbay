"""Desktop helpers the TUI uses for the clipboard and folders."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from wingbay.tui.desktop import Desktop


def test_open_folder_refuses_a_missing_folder(tmp_path: Path) -> None:
    assert not Desktop().open_folder(str(tmp_path / "missing"))


def test_open_folder_refuses_a_file(tmp_path: Path) -> None:
    file = tmp_path / "run.log"
    file.write_text("", encoding="utf-8")

    assert not Desktop().open_folder(str(file))


def test_reveal_refuses_a_log_that_is_gone(tmp_path: Path) -> None:
    assert not Desktop().reveal(str(tmp_path / "20260102-030405.log"))


@pytest.mark.parametrize(
    ("platform", "command"),
    [
        ("win32", '"{explorer}" /select,"{file}"'),
        ("darwin", ["open", "-R", "{file}"]),
        ("linux", ["xdg-open", "{folder}"]),
    ],
)
def test_reveal_shows_a_file_in_its_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, command: str | list[str]
) -> None:
    started: list[str | list[str]] = []
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(subprocess, "Popen", started.append)
    monkeypatch.setenv("SYSTEMROOT", str(tmp_path))
    file = tmp_path / "my run.log"
    file.touch()

    def fill(text: str) -> str:
        return text.format(explorer=tmp_path / "explorer.exe", file=file, folder=tmp_path)

    assert Desktop().reveal(str(file))
    assert started == [fill(command) if isinstance(command, str) else [fill(c) for c in command]]
