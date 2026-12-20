"""The app's own log goes to a file, and quitting never waits for WinGet."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from wingbay.__main__ import AppLog, Backends
from wingbay.core.ports import BrokerProblem, BrokerState


@pytest.fixture(autouse=True)
def root_logger() -> Iterator[None]:
    """Give the root logger its handlers back."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    root.handlers = []
    yield
    for handler in root.handlers:
        handler.close()
    root.handlers = handlers
    root.setLevel(level)


def test_records_go_to_the_file_and_not_the_terminal(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "logs" / AppLog.NAME
    AppLog.start(path, "warning")
    assert not path.exists(), "no file until there is something to write"

    logging.getLogger("wingbay.core.executor").warning("the broker refused")

    assert "WARNING wingbay.core.executor: the broker refused" in path.read_text("utf-8")
    assert capfd.readouterr() == ("", "")


def test_a_log_that_cannot_be_written_stays_silent(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("", encoding="utf-8")
    AppLog.start(blocked / AppLog.NAME, "warning")

    logging.getLogger("wingbay").warning("lost")

    assert capfd.readouterr() == ("", "")


def test_doctor_fails_a_broker_that_would_refuse() -> None:
    problem = BrokerProblem("the setting X is on", "Run this:\n  winget settings --disable X")

    check = Backends.broker_check(BrokerState.READY, problem)

    assert not check.ok
    assert check.detail == ("Blocked (the setting X is on). Run this: winget settings --disable X")
    assert Backends.broker_check(BrokerState.READY).ok
