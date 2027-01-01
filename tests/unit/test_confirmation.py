"""A step counts as done only once WinGet lists what it should have left."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Final, override

import pytest

from tests.support import builders
from tests.support.builders import ProgressLog
from wingbay.demo import FakeCatalog, FakeWorld
from wingbay.packages import Action, CatalogError, InstallerScope
from wingbay.planning import Plan, PlanItem
from wingbay.runs import CancelToken, ItemResult, ItemStatus, ProgressSink, WingetInstalled
from wingbay.runs.adapters.installed import ListedVersions
from wingbay.runs.core.confirmation import NOTE_SECONDS, WAIT_SECONDS, Confirmation
from wingbay.runs.core.executor import Executor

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

    def versions(self, package_id: str, scope: InstallerScope) -> tuple[str, ...] | None:  # noqa: ARG002 - protocol signature
        return None


class SideBySide(State):
    """A package that stays installed, with its versions from a script."""

    def __init__(self, *listed: tuple[str, ...] | None) -> None:
        super().__init__(True)
        self.listed = list(listed)

    @override
    def versions(self, package_id: str, scope: InstallerScope) -> tuple[str, ...] | None:
        return self.listed.pop(0) if len(self.listed) > 1 else self.listed[0]


class Versions(FakeCatalog):
    """Lists installed versions from a script; the last answer repeats, None cannot be read."""

    def __init__(self, *answers: tuple[str, ...] | None) -> None:
        super().__init__(FakeWorld())
        self.answers = list(answers)

    @override
    def installed_versions(self, package_id: str) -> tuple[str, ...]:
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if answer is None:
            msg = "the bridge stopped"
            raise CatalogError(msg)
        return answer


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
    """One step run through the executor with a scripted installed state."""

    def __init__(
        self, state: State, result: ItemResult = DONE, catalog: Versions | None = None
    ) -> None:
        self.time = Time()
        self.log = ProgressLog()
        self.cancel = CancelToken()
        self.executor = Executor(
            Runner(result),
            confirmation=Confirmation(state, self.time.sleep, self.time.clock, catalog),
        )

    def run(self, item: PlanItem | None = None) -> ItemResult:
        plan = Plan((item or builders.item(1, action=Action.UNINSTALL, target=None),))
        return self.executor.run(plan, self.log, self.cancel).results[1]

    @property
    def notes(self) -> list[str]:
        return [e.output for e in self.log.events if e.output.startswith("Waiting for WinGet")]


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
    assert case.notes[0].startswith("Waiting for WinGet to confirm the uninstall: ")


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
        confirmation=Confirmation(State(True), sleep, case.time.clock),
    )
    result = case.run()

    assert result.status is ItemStatus.FAILED
    assert case.time.now == pytest.approx(2.0)


def test_wingets_word_stands_when_the_state_cannot_be_read() -> None:
    assert Case(State(None)).run() == DONE


@pytest.mark.parametrize(
    ("action", "result"),
    [
        (Action.INSTALL, ItemResult(1, ItemStatus.FAILED, exit_code=1603)),
        (Action.INSTALL, ItemResult(1, ItemStatus.SUCCEEDED, 3010, reboot_required=True)),
        (Action.UPGRADE, ItemResult(1, ItemStatus.SUCCEEDED, 3010, reboot_required=True)),
        (Action.UNINSTALL, ItemResult(1, ItemStatus.FAILED, exit_code=1603)),
        (Action.UNINSTALL, ItemResult(1, ItemStatus.SUCCEEDED, 3010, reboot_required=True)),
    ],
)
def test_other_results_are_not_checked(action: Action, result: ItemResult) -> None:
    state = State(True)

    assert Case(state, result).run(builders.item(1, action=action)) == result
    assert state.asked == []


def test_an_install_waits_until_the_package_is_listed() -> None:
    case = Case(State(False, True))

    assert case.run(builders.item(1, action=Action.INSTALL)) == DONE
    assert case.time.now == pytest.approx(2.0)
    assert case.notes[0].startswith("Waiting for WinGet to confirm the install: ")


def test_an_install_fails_when_the_package_is_never_listed() -> None:
    result = Case(State(False)).run(builders.item(1, action=Action.INSTALL))

    assert result.status is ItemStatus.FAILED
    assert "is not listed as installed; its installer may still be running" in result.message


def upgrade(old: str | None = "1.0", target: str | None = "2.0") -> PlanItem:
    item = builders.item(1, action=Action.UPGRADE)
    package = replace(item.package, installed_version=old)
    return replace(item, package=package, target_version=target)


@pytest.mark.parametrize(
    ("item", "listed"),
    [
        pytest.param(upgrade(), ("2.0",), id="target"),
        pytest.param(upgrade(), ("2.0.0.0",), id="target-with-more-zeros"),
        pytest.param(upgrade(), ("1.0", "2.0"), id="side-by-side"),
        pytest.param(upgrade(), ("1.9.7",), id="registers-another-version"),
        pytest.param(upgrade(target=None), ("1.1",), id="no-target"),
        pytest.param(upgrade(old="Unknown"), ("Unknown",), id="unknown-version"),
        pytest.param(upgrade(old=None), ("1.0",), id="no-old-version"),
        pytest.param(upgrade(), None, id="cannot-be-read"),
    ],
)
def test_an_upgrade_is_done_at_once(item: PlanItem, listed: tuple[str, ...] | None) -> None:
    case = Case(State(True), catalog=Versions(listed))

    assert case.run(item) == DONE
    assert case.time.now == 0


def test_an_upgrade_waits_for_an_installer_that_outlives_winget() -> None:
    case = Case(State(True), catalog=Versions(("1.0",), (), ("2.0",)))

    assert case.run(upgrade()) == DONE
    assert case.time.now == pytest.approx(4.0)


@pytest.mark.parametrize("listed", [("1.0",), ("1.0.0",), ("1.0", "1.5")])
def test_an_upgrade_fails_when_the_old_version_stays(listed: tuple[str, ...]) -> None:
    result = Case(State(True), catalog=Versions(listed)).run(upgrade())

    assert result.status is ItemStatus.FAILED
    assert "is still at version 1.0; its installer" in result.message
    assert not result.old_removed


def test_an_upgrade_that_left_nothing_installed_is_marked_for_a_new_install() -> None:
    result = Case(State(False), catalog=Versions(())).run(upgrade())

    assert result.status is ItemStatus.FAILED
    assert result.old_removed


def one_version(version: str = "1.0") -> PlanItem:
    return builders.item(1, action=Action.UNINSTALL, target=version)


def test_removing_one_version_is_done_while_another_stays() -> None:
    case = Case(SideBySide(("2.0", "1.0"), ("2.0",)))

    assert case.run(one_version()).status is ItemStatus.SUCCEEDED
    assert len(case.notes) == 1, "it waited while the version was still listed"


def test_a_version_that_stays_fails_by_name() -> None:
    result = Case(SideBySide(("2.0", "1.0"))).run(one_version())

    assert result.status is ItemStatus.FAILED
    assert "Item1 1.0 is still installed" in result.message


def test_versions_that_cannot_be_read_leave_the_reported_result() -> None:
    assert Case(SideBySide(None)).run(one_version()).status is ItemStatus.SUCCEEDED


class TestListedVersions:
    """The Version column of ``winget list``, in any display language."""

    @pytest.mark.parametrize(
        ("rows", "expected"),
        [
            (["Contoso App 2.0  Contoso.App 2.0-1 3.0 winget"], ("2.0-1",)),
            (
                [
                    "Contoso App 2.0  Contoso.App 2.0 3.0 winget",
                    "Contoso App 1.0  Contoso.App 1.0     winget",
                ],
                ("2.0", "1.0"),
            ),
            (["Contoso.App contoso.app 1.0 winget"], ("1.0",)),
            (["App Contoso.App > 1.2 winget"], ("> 1.2",)),
            (["App Contoso.App 1.0 winget", "App Contoso.App 1.0 winget"], ("1.0",)),
            (["App Contoso.App 1.\u2026 winget"], None),
            (["App Contoso.App"], None),
            (["App Contoso.App --force winget"], None),
            (["App Conto\u2026 1.0 winget"], None),
        ],
    )
    def test_rows(self, rows: list[str], expected: tuple[str, ...] | None) -> None:
        table = "\n".join(["Nom  ID  Version  Source", "-" * 30, *rows])

        assert ListedVersions.read(table, "Contoso.App") == expected


class TestWingetInstalled:
    """The adapter runs ``winget list`` and reads its exit code, then its table for versions."""

    def test_versions_come_from_the_installed_scope(self, monkeypatch: pytest.MonkeyPatch) -> None:
        commands: list[Sequence[str]] = []

        def run(command: Sequence[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
            commands.append(command)
            return subprocess.CompletedProcess(command, 0, b"App Contoso.App 2.0\r\n")

        monkeypatch.setattr(subprocess, "run", run)

        found = WingetInstalled(["winget"]).versions("Contoso.App", InstallerScope.USER)

        assert found == ("2.0",)
        assert list(commands[0])[5:7] == ["--scope", "user"]

    @pytest.mark.parametrize(("code", "expected"), [(NOT_FOUND, ()), (7, None)])
    def test_versions_follow_the_exit_code(
        self, monkeypatch: pytest.MonkeyPatch, code: int, expected: tuple[str, ...] | None
    ) -> None:
        monkeypatch.setattr(
            subprocess, "run", lambda command, **_: subprocess.CompletedProcess(command, code, b"")
        )

        installed = WingetInstalled(["winget"])

        assert installed.versions("Contoso.App", InstallerScope.UNKNOWN) == expected

    def test_versions_need_a_winget_that_starts(self, tmp_path: Path) -> None:
        missing = WingetInstalled([str(tmp_path / "missing.exe")])

        assert missing.versions("Contoso.App", InstallerScope.UNKNOWN) is None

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
