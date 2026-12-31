"""``wgb self-upgrade``: in this terminal, start to finish (ADR-0027)."""

from __future__ import annotations

import io
import os
import shutil
import sys
import zipfile
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING, override

import pytest

from tests.support.tool_dir import LAUNCHER, ToolDir
from wingbay.cli import Cli, ExitCode, Parser, StreamTerminal
from wingbay.demo import FakeCatalog, FakeRunner, FakeWorld
from wingbay.runs import PackageService, PortableProcesses, ProcessTree
from wingbay.self_upgrade import Install, SelfUpgrade
from wingbay.self_upgrade.install import REPAIR
from wingbay.self_upgrade.upgrade import BROKER_ASK, Commands, OtherWindows

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from wingbay.self_upgrade import Terminal

NEW_LAUNCHER = b"MZ synthetic launcher, next version"
UV = "C:/uv/uv.exe"


class Screen:
    """Records what the upgrade says and asks."""

    def __init__(self, *, answer: bool | None = None) -> None:
        self.answer = answer
        self.lines: list[str] = []
        self.errors: list[str] = []
        self.questions: list[str] = []

    def say(self, text: str, *, error: bool = False) -> None:
        (self.errors if error else self.lines).append(text)

    def ask(self, question: str) -> bool | None:
        self.questions.append(question)
        return self.answer


class Pc:
    """A synthetic uv and the Wingbay commands it installs."""

    def __init__(self, tool: ToolDir) -> None:
        self.tool = tool
        self.version = "0.11.1"
        self.offered = "0.12.0"
        self.broker = "Elevated Broker: Not Installed"
        self.uv_exit = 0
        self.broker_exit = 0
        self.copies_launchers = True
        self.windows: list[list[str]] = []
        self.ran: list[list[str]] = []

    def run(self, command: Sequence[str]) -> int:
        self.ran.append(list(command))
        if command[0] != UV:
            return self.broker_exit
        held = "specifier" in self.tool.receipt.read_text(encoding="utf-8").split("contoso")[0]
        if self.uv_exit == 0 and not held:
            self.version = self.offered
            for launcher in self.tool.install.launchers():
                launcher.source.write_bytes(NEW_LAUNCHER)
                if self.copies_launchers:
                    launcher.installed.write_bytes(NEW_LAUNCHER)
        return self.uv_exit

    def read(self, command: Sequence[str]) -> str:
        return self.broker if "status" in command else f"wingbay {self.version}"

    def others(self, _install: Install) -> list[str]:
        return self.windows.pop(0) if self.windows else []

    def upgrade(self, screen: Screen, *, latest: str = "0.12.0", uv: str | None = UV) -> bool:
        return SelfUpgrade(
            self.tool.install,
            "0.11.1",
            latest=lambda: latest,
            uv=lambda: uv,
            run=self.run,
            read=self.read,
            others=self.others,
            sleep=lambda _seconds: None,
        ).run(screen)


@pytest.fixture
def pc(tmp_path: Path) -> Pc:
    return Pc(ToolDir(tmp_path))


# The upgrade


def test_it_upgrades_here_and_then_returns(pc: Pc) -> None:
    screen = Screen()

    assert pc.upgrade(screen)

    assert pc.ran == [[UV, "tool", "upgrade", "wingbay"]], "nothing else runs, Wingbay included"
    assert screen.lines == ["Upgrading Wingbay 0.11.1 to 0.12.0.", "Wingbay is now 0.12.0."]
    assert screen.errors == []
    assert screen.questions == []


def test_it_waits_for_other_windows_and_names_them_once(pc: Pc) -> None:
    pc.windows = [["wgb.exe (7)"], ["wgb.exe (7)"], ["wgb.exe (8)"]]
    screen = Screen()

    assert pc.upgrade(screen)

    waits = [line for line in screen.lines if line.startswith("Waiting")]
    assert waits == [
        "Waiting for other Wingbay windows to close: wgb.exe (7)",
        "Waiting for other Wingbay windows to close: wgb.exe (8)",
    ]


def test_a_launcher_uv_did_not_copy_is_restored(pc: Pc) -> None:
    pc.copies_launchers = False

    assert pc.upgrade(Screen())

    assert (pc.tool.bin / "wgb.exe").read_bytes() == NEW_LAUNCHER
    assert pc.tool.install.problems() == []


def test_a_failed_uv_run_says_so_and_keeps_the_commands(pc: Pc) -> None:
    pc.uv_exit = 2
    screen = Screen()

    assert not pc.upgrade(screen)

    assert screen.errors[0] == "The upgrade did not finish."
    assert screen.errors[-1].endswith(REPAIR)
    assert (pc.tool.bin / "wgb.exe").read_bytes() == LAUNCHER


def test_a_command_that_does_not_run_is_a_failure(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_command: Sequence[str]) -> str:
        raise FileNotFoundError

    monkeypatch.setattr(pc, "read", broken)
    screen = Screen()

    assert not pc.upgrade(screen)
    assert screen.errors[0] == "The upgrade did not finish."


def test_a_version_uv_holds_back_is_not_reported_as_an_upgrade(pc: Pc) -> None:
    pc.offered = "0.11.1"
    screen = Screen()

    assert not pc.upgrade(screen)
    assert screen.errors == [
        "uv did not install a newer version; Wingbay is still 0.11.1.",
        f"Close Wingbay, then run: {REPAIR}",
    ]


def test_an_exact_pin_does_not_hold_the_upgrade_back(pc: Pc) -> None:
    pc.tool.require("==0.11.1")
    screen = Screen()

    assert pc.upgrade(screen)

    assert "uv had pinned Wingbay to 0.11.1. This upgrade removes the pin." in screen.lines
    assert screen.lines[-1] == "Wingbay is now 0.12.0."
    assert pc.tool.install.pinned() is None


@pytest.mark.parametrize(("uv_exit", "offered"), [(2, "0.12.0"), (0, "0.11.1")])
def test_an_upgrade_that_changes_nothing_keeps_the_pin(pc: Pc, uv_exit: int, offered: str) -> None:
    pc.tool.require("==0.11.1")
    before = pc.tool.receipt.read_text(encoding="utf-8")
    pc.uv_exit, pc.offered = uv_exit, offered

    assert not pc.upgrade(Screen())

    assert pc.tool.receipt.read_text(encoding="utf-8") == before


def test_a_range_the_user_chose_holds_the_upgrade_back(pc: Pc) -> None:
    pc.tool.require("<0.12")
    screen = Screen()

    assert not pc.upgrade(screen)

    assert pc.tool.receipt.read_text(encoding="utf-8").count("<0.12") == 1
    assert screen.errors[-1].endswith(REPAIR)


def test_the_newest_version_does_nothing(pc: Pc) -> None:
    screen = Screen()

    assert pc.upgrade(screen, latest="0.11.1")
    assert screen.lines == ["Wingbay 0.11.1 is the newest version."]
    assert pc.ran == []


def test_the_newest_version_still_reports_broken_commands(pc: Pc) -> None:
    (pc.tool.bin / "wgb.exe").unlink()
    screen = Screen()

    assert not pc.upgrade(screen, latest="0.11.1")
    assert screen.errors[-1].endswith(REPAIR)
    assert pc.ran == []


def test_another_installer_gets_its_own_command(tmp_path: Path) -> None:
    prefix = tmp_path / "pipx" / "venvs" / "wingbay"
    screen = Screen()

    assert not SelfUpgrade(Install(prefix, prefix / "wingbay"), "0.11.1").run(screen)
    assert screen.errors == [
        "Wingbay is installed as a pipx; it cannot upgrade itself.",
        "Close Wingbay, then run: pipx upgrade wingbay",
    ]


def test_an_unreachable_pypi_changes_nothing(pc: Pc) -> None:
    def offline() -> str:
        raise OSError("no network")

    screen = Screen()

    assert not SelfUpgrade(pc.tool.install, "0.11.1", latest=offline, run=pc.run).run(screen)
    assert screen.errors == ["Cannot check PyPI for a newer version: no network"]
    assert pc.ran == []


def test_a_missing_uv_gets_the_command_to_run(pc: Pc) -> None:
    screen = Screen()

    assert not pc.upgrade(screen, uv=None)
    assert screen.errors == [
        "uv is not on PATH.",
        f"Close Wingbay, then run: {REPAIR}",
    ]


# The broker


def test_an_outdated_broker_is_updated_after_a_yes(pc: Pc) -> None:
    pc.broker = "Elevated Broker: Hash Mismatch"
    screen = Screen(answer=True)

    assert pc.upgrade(screen)

    assert screen.questions == [BROKER_ASK]
    assert pc.ran[-1] == [str(pc.tool.bin / "wgb.exe"), "broker", "install"]
    assert screen.lines[-1] == "Wingbay is now 0.12.0."


@pytest.mark.parametrize(("answer", "exit_code"), [(False, 0), (True, 1)])
def test_a_broker_left_alone_names_the_command(pc: Pc, *, answer: bool, exit_code: int) -> None:
    pc.broker = "Elevated Broker: Hash Mismatch"
    pc.broker_exit = exit_code
    screen = Screen(answer=answer)

    assert pc.upgrade(screen), "Wingbay itself was upgraded"
    assert screen.lines[-1] == (
        "The broker was not updated. To update it later, run: wingbay broker install"
    )


def test_without_a_terminal_the_broker_is_never_installed(pc: Pc) -> None:
    pc.broker = "Elevated Broker: Hash Mismatch"
    screen = Screen(answer=None)

    assert pc.upgrade(screen)
    assert len(pc.ran) == 1
    assert screen.lines[-1].endswith("run: wingbay broker install")


@pytest.mark.parametrize("status", ["Not Installed", "Ready"])
def test_a_broker_that_needs_nothing_is_not_mentioned(pc: Pc, status: str) -> None:
    pc.broker = f"Elevated Broker: {status}"
    screen = Screen(answer=True)

    assert pc.upgrade(screen)
    assert screen.questions == []


# Launchers


def test_each_launcher_moves_aside_and_a_copy_takes_its_place(pc: Pc) -> None:
    pc.tool.install.release_launchers()

    asides = sorted(path.name for path in pc.tool.bin.glob("*.old"))
    assert asides == [f"wgb.exe.{os.getpid()}.old", f"wingbay.exe.{os.getpid()}.old"]
    assert pc.tool.install.problems() == []

    pc.tool.install.sweep()
    assert not list(pc.tool.bin.glob("*.old"))


@pytest.mark.skipif(not Path("/proc/self/fd").exists(), reason="lists open files through /proc")
def test_a_launcher_python_reads_as_a_zip_is_let_go(
    pc: Pc, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launcher = tmp_path / "running.exe"
    with zipfile.ZipFile(launcher, "w") as archive:
        archive.writestr("__main__.py", "")
    monkeypatch.syspath_prepend(str(launcher))
    metadata.version("pytest")

    def held() -> bool:
        links = list(Path("/proc/self/fd").iterdir())
        return any(os.path.realpath(link) == str(launcher) for link in links)

    assert held(), "importlib.metadata keeps the archive open"

    pc.tool.install.release_launchers()

    assert not held()


def test_a_launcher_that_cannot_be_copied_goes_back(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_source: Path, _target: Path) -> None:
        raise PermissionError("in use")

    monkeypatch.setattr(shutil, "copy2", refuse)
    screen = Screen()

    assert not pc.upgrade(screen)
    assert screen.errors[0].endswith("in use")
    assert (pc.tool.bin / "wgb.exe").read_bytes() == LAUNCHER
    assert pc.ran == []


def test_a_launcher_that_still_runs_is_left_for_the_next_start(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    def in_use(_path: Path) -> None:
        raise PermissionError

    monkeypatch.setattr(Path, "unlink", in_use)
    pc.tool.install.release_launchers()

    pc.tool.install.sweep()

    assert list(pc.tool.bin.glob("*.old"))


# Processes


def test_other_windows_leave_out_the_processes_of_this_command(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    wgb = str(pc.tool.bin / "wgb.exe")
    python = str(pc.tool.prefix / "Scripts" / "python.exe")
    processes = [(10, wgb), (11, python), (20, wgb), (21, python), (30, "/elsewhere/python.exe")]
    monkeypatch.setattr(PortableProcesses, "processes", staticmethod(lambda: processes))
    monkeypatch.setattr(ProcessTree, "ancestors", staticmethod(lambda _pid: [11, 10, 5]))

    assert OtherWindows.running(pc.tool.install) == ["wgb.exe (20)", "python.exe (21)"]


def test_ancestors_follow_parents_and_stop_at_a_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    tree = {4: (3, "d"), 3: (2, "c"), 2: (3, "b")}
    monkeypatch.setattr("wingbay.runs.adapters.process_tree.sys.platform", "win32")
    monkeypatch.setattr(ProcessTree, "_snapshot", staticmethod(lambda: tree))

    assert ProcessTree.ancestors(4) == [3, 2]


def test_commands_run_here_or_are_read() -> None:
    assert Commands.run([sys.executable, "-c", "raise SystemExit(3)"]) == 3
    assert Commands.read([sys.executable, "-c", "print('hello')"]) == "hello"
    assert Commands.read([sys.executable, "-c", "print('no'); raise SystemExit(1)"]) == ""


# The CLI


class Tty(io.StringIO):
    """Typed input from a terminal."""

    @override
    def isatty(self) -> bool:
        return True


@pytest.mark.parametrize(
    ("typed", "answer"), [("\n", True), ("y\n", True), ("n\n", False), ("", False)]
)
def test_enter_means_yes_and_the_end_of_input_means_no(typed: str, *, answer: bool) -> None:
    out = io.StringIO()

    assert StreamTerminal(out, io.StringIO(), Tty(typed)).ask("Update it now?") is answer
    assert out.getvalue() == "Update it now? [Y/n] "


def test_without_a_terminal_nothing_is_asked() -> None:
    out = io.StringIO()

    assert StreamTerminal(out, io.StringIO(), io.StringIO("y\n")).ask("Update it now?") is None
    assert out.getvalue() == ""


def cli_with(
    self_upgrade: Callable[[Terminal], bool] | None,
) -> tuple[Cli, io.StringIO, io.StringIO]:
    out, err = io.StringIO(), io.StringIO()
    service = PackageService(FakeCatalog(FakeWorld.generate(1)), FakeRunner(FakeWorld.generate(1)))
    return Cli(service, out=out, err=err, self_upgrade=self_upgrade), out, err


@pytest.mark.parametrize(("ok", "code"), [(True, ExitCode.OK), (False, ExitCode.ERROR)])
def test_the_exit_code_says_whether_wingbay_was_upgraded(*, ok: bool, code: ExitCode) -> None:
    def upgrade(terminal: Terminal) -> bool:
        terminal.say("A result.", error=not ok)
        return ok

    cli, out, err = cli_with(upgrade)

    assert cli.run(Parser.build().parse_args(["self-upgrade"])) is code
    assert (out if ok else err).getvalue() == "A result.\n"


def test_self_upgrade_without_an_installer_says_so() -> None:
    cli, _out, err = cli_with(None)

    assert cli.run(Parser.build().parse_args(["self-upgrade"])) is ExitCode.ERROR
    assert "cannot upgrade itself" in err.getvalue()


def test_upgrade_without_ids_points_to_self_upgrade() -> None:
    cli, out, _err = cli_with(None)

    assert cli.run(Parser.build().parse_args(["upgrade"])) is ExitCode.OK
    assert out.getvalue() == "Nothing to do. To upgrade Wingbay itself, run: wgb self-upgrade\n"
