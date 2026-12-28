"""An uninstall counts as done only once WinGet no longer lists the package."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import pytest

from tests.support import builders
from tests.support.builders import ProgressLog
from wingbay.packages import Action
from wingbay.planning import Plan, PlanItem
from wingbay.runs import CancelToken, ItemResult, ItemStatus, ProgressSink, WingetInstalled
from wingbay.runs.core.executor import Executor
from wingbay.runs.core.removal import NOTE_SECONDS, WAIT_SECONDS, RemovalCheck

NOT_FOUND: Final = 0x8A150014


class Runner:
    """Reports the same result for every item."""

    def __init__(self, result: ItemResult) -> None:
        self.result = result

    def run(
        self,
        item: PlanItem,  # noqa: ARG002 - protocol signature
        progress: ProgressSink,  # noqa: ARG002 - protocol signature
        installer_log: str | None = None,  # noqa: ARG002 - protocol signature
        cancel: CancelToken | None = None,  # noqa: ARG002 - protocol signature
    ) -> ItemResult:
        return self.result


class State:
    """Answers from a script; the last answer repeats."""

    def __init__(self, *answers: bool | None) -> None:
        self.answers = list(answers)
        self.asked: list[str] = []

    def is_installed(self, package_id: str) -> bool | None:
        self.asked.append(package_id)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class Time:
    """A clock that only sleeping moves."""

    def __init__(self) -> None:
        self.now = 0.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def clock(self) -> float:
        return self.now


DONE: Final = ItemResult(1, ItemStatus.SUCCEEDED, exit_code=0)


class Case:
    """One uninstall run through the executor with a scripted installed state."""

    def __init__(self, state: State, result: ItemResult = DONE) -> None:
        self.time = Time()
        self.log = ProgressLog()
        self.cancel = CancelToken()
        self.executor = Executor(
            Runner(result), removal=RemovalCheck(state, self.time.sleep, self.time.clock)
        )

    def run(self, item: PlanItem | None = None) -> ItemResult:
        plan = Plan((item or builders.item(1, action=Action.UNINSTALL),))
        return self.executor.run(plan, self.log, self.cancel).results[1]

    @property
    def notes(self) -> list[str]:
        return [e.output for e in self.log.events if "still installed" in e.output]


def test_an_uninstall_is_done_at_once_when_the_package_is_gone() -> None:
    state = State(False)
    case = Case(state)

    result = case.run()

    assert result == DONE
    assert state.asked == [builders.item(1).package.id]
    assert case.time.now == 0
    assert case.notes == []


def test_an_uninstall_waits_for_an_uninstaller_that_outlives_winget() -> None:
    case = Case(State(True, True, False))

    result = case.run()

    assert result == DONE
    assert case.time.now == pytest.approx(4.0)
    assert len(case.notes) == 1
    assert case.notes[0].startswith("Waiting for the uninstaller to finish: ")


def test_an_uninstall_fails_when_the_package_stays_installed() -> None:
    case = Case(State(True))

    result = case.run()

    assert result.status is ItemStatus.FAILED
    assert result.message.startswith("WinGet reported success, but ")
    assert "is still installed" in result.message
    assert case.time.now == pytest.approx(WAIT_SECONDS)
    assert len(case.notes) == WAIT_SECONDS / NOTE_SECONDS


def test_interrupting_ends_the_wait() -> None:
    case = Case(State(True))

    case.log = ProgressLog()
    real_sleep = case.time.sleep

    def sleep(seconds: float) -> None:
        real_sleep(seconds)
        case.cancel.interrupt()

    case.executor = Executor(
        Runner(DONE),
        removal=RemovalCheck(State(True), sleep, case.time.clock),
    )
    result = case.run()

    assert result.status is ItemStatus.FAILED
    assert case.time.now == pytest.approx(2.0)


def test_wingets_word_stands_when_the_state_cannot_be_read() -> None:
    assert Case(State(None)).run() == DONE


@pytest.mark.parametrize(
    ("action", "result"),
    [
        (Action.INSTALL, DONE),
        (Action.UPGRADE, DONE),
        (Action.UNINSTALL, ItemResult(1, ItemStatus.FAILED, exit_code=1603)),
        (Action.UNINSTALL, ItemResult(1, ItemStatus.SUCCEEDED, 3010, reboot_required=True)),
    ],
)
def test_other_results_are_not_checked(action: Action, result: ItemResult) -> None:
    state = State(True)

    assert Case(state, result).run(builders.item(1, action=action)) == result
    assert state.asked == []


class TestWingetInstalled:
    """The adapter reads WinGet's exit code, never its table."""

    @staticmethod
    def winget(tmp_path: Path, code: int) -> Sequence[str]:
        script = tmp_path / "winget.py"
        script.write_text(
            "import pathlib, sys\n"
            "pathlib.Path(__file__).with_name('args').write_text('|'.join(sys.argv[1:]))\n"
            f"sys.exit({code})\n",
            encoding="utf-8",
        )
        return [sys.executable, str(script)]

    @pytest.mark.parametrize(("code", "expected"), [(0, True), (7, None)])
    def test_exit_codes(self, tmp_path: Path, code: int, expected: bool | None) -> None:
        assert WingetInstalled(self.winget(tmp_path, code)).is_installed("Contoso.App") is expected
        assert (tmp_path / "args").read_text(encoding="utf-8") == (
            "list|--exact|--id|Contoso.App|--disable-interactivity|--accept-source-agreements"
        )

    @pytest.mark.parametrize("code", [NOT_FOUND, NOT_FOUND - 2**32])
    def test_no_match_means_not_installed(self, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
        def run(command: Sequence[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
            return subprocess.CompletedProcess(command, code)

        monkeypatch.setattr(subprocess, "run", run)

        assert WingetInstalled(["winget"]).is_installed("Contoso.App") is False

    def test_a_winget_that_cannot_start_says_nothing(self, tmp_path: Path) -> None:
        assert WingetInstalled([str(tmp_path / "missing.exe")]).is_installed("Contoso.App") is None

    def test_no_winget_on_path_says_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PATH", str(tmp_path))
        monkeypatch.chdir(tmp_path)

        assert WingetInstalled().is_installed("Contoso.App") is None
