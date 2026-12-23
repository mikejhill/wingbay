"""WinGBay's own install: launcher checks and ``wgb self-upgrade`` (ADR-0020)."""

from __future__ import annotations

import io
import json
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from wingbay.__main__ import Application, Backend, Backends
from wingbay.backend import install as install_module
from wingbay.backend.fake import FakeCatalog, FakeRunner, FakeWorld
from wingbay.backend.install import (
    HELPER,
    REPAIR,
    Install,
    InstallKind,
    PyPI,
    SelfUpgrade,
)
from wingbay.cli import Cli, ExitCode, Parser
from wingbay.config import Settings
from wingbay.core.service import PackageService

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

LAUNCHER = b"MZ synthetic launcher"


class ToolDir:
    """A synthetic uv tool install: the tool folder, its receipt, and uv's bin folder."""

    def __init__(self, root: Path, names: Sequence[str] = ("wgb", "wingbay")) -> None:
        self.prefix = root / "tools" / "wingbay"
        self.bin = root / "bin"
        scripts = self.prefix / "Scripts"
        scripts.mkdir(parents=True)
        self.bin.mkdir()
        entries = []
        for name in names:
            (scripts / f"{name}.exe").write_bytes(LAUNCHER)
            (self.bin / f"{name}.exe").write_bytes(LAUNCHER)
            path = (self.bin / f"{name}.exe").as_posix()
            entries.append(f'    {{ name = "{name}", install-path = "{path}", from = "wingbay" }},')
        receipt = "\n".join(
            ["[tool]", 'requirements = [{ name = "wingbay" }]', "entrypoints = [", *entries, "]"]
        )
        (self.prefix / "uv-receipt.toml").write_text(receipt + "\n", encoding="utf-8")
        self.install = Install(self.prefix, self.prefix / "Lib" / "site-packages" / "wingbay")


@pytest.fixture
def tool(tmp_path: Path) -> ToolDir:
    return ToolDir(tmp_path)


# Kind of install


def test_a_uv_receipt_means_a_uv_tool_install(tool: ToolDir) -> None:
    assert tool.install.kind is InstallKind.UV


def test_a_pipx_venv_is_a_pipx_install(tmp_path: Path) -> None:
    prefix = tmp_path / "pipx" / "venvs" / "wingbay"

    assert Install(prefix, prefix / "Lib" / "wingbay").kind is InstallKind.PIPX


def test_a_package_inside_its_environment_is_a_pip_install(tmp_path: Path) -> None:
    assert Install(tmp_path, tmp_path / "Lib" / "wingbay").kind is InstallKind.PIP


def test_a_package_outside_its_environment_is_a_source_checkout(tmp_path: Path) -> None:
    install = Install(tmp_path / ".venv", tmp_path / "src" / "wingbay")

    assert install.kind is InstallKind.SOURCE
    assert install.upgrade_hint() == "Close WinGBay, then run git pull and uv sync in the checkout."


@pytest.mark.parametrize(
    ("kind_dir", "command"),
    [("uv", "uv tool upgrade wingbay"), ("pipx", "pipx upgrade wingbay")],
)
def test_the_upgrade_hint_names_the_installer(tmp_path: Path, kind_dir: str, command: str) -> None:
    if kind_dir == "uv":
        install = ToolDir(tmp_path).install
    else:
        prefix = tmp_path / "pipx" / "venvs" / "wingbay"
        install = Install(prefix, prefix / "wingbay")

    assert install.upgrade_hint() == f"Close WinGBay, then run: {command}"


def test_a_pip_hint_uses_this_python(tmp_path: Path) -> None:
    hint = Install(tmp_path, tmp_path / "wingbay").upgrade_hint()

    assert hint.endswith("-m pip install --upgrade wingbay")


# Launcher check


def test_launchers_come_from_the_receipt(tool: ToolDir) -> None:
    launchers = tool.install.launchers()

    assert [launcher.name for launcher in launchers] == ["wgb", "wingbay"]
    assert launchers[0].installed == tool.bin / "wgb.exe"
    assert launchers[0].source == tool.prefix / "Scripts" / "wgb.exe"


def test_matching_launchers_are_no_problem(tool: ToolDir) -> None:
    assert tool.install.problems() == []


def test_a_missing_launcher_is_reported_with_the_repair(tool: ToolDir) -> None:
    (tool.bin / "wingbay.exe").unlink()

    assert tool.install.problems() == [
        f"The wingbay command is missing from {tool.bin}.",
        f"To repair it, close WinGBay, then run: {REPAIR}",
    ]


def test_a_stale_launcher_is_reported_with_the_repair(tool: ToolDir) -> None:
    (tool.bin / "wgb.exe").write_bytes(b"MZ an older launcher")

    problems = tool.install.problems()

    assert problems[0] == f"The wgb command in {tool.bin} is out of date."
    assert problems[-1].endswith(REPAIR)


def test_the_repair_is_the_command_verified_to_restore_launchers() -> None:
    assert REPAIR == "uv tool install wingbay --force"


def test_a_launcher_without_its_source_copy_is_not_guessed_at(tool: ToolDir) -> None:
    (tool.prefix / "Scripts" / "wgb.exe").unlink()

    assert tool.install.problems() == []


def test_no_receipt_means_nothing_to_check(tmp_path: Path) -> None:
    assert Install(tmp_path, tmp_path / "wingbay").problems() == []


def test_a_broken_receipt_means_nothing_to_check(tool: ToolDir) -> None:
    (tool.prefix / "uv-receipt.toml").write_text("[tool", encoding="utf-8")

    assert tool.install.launchers() == []


def test_an_unreadable_launcher_never_blocks_startup(
    tool: ToolDir, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_path: Path) -> str:
        raise PermissionError

    monkeypatch.setattr(Install, "digest", staticmethod(refuse))

    assert tool.install.problems() == []


# Versions


@pytest.mark.parametrize(
    ("latest", "current", "newer"),
    [
        ("0.12.0", "0.11.1", True),
        ("0.11.10", "0.11.9", True),
        ("1.0.0", "0.99.0", True),
        ("0.11.1", "0.11.1", False),
        ("0.11.0", "0.11.1", False),
        ("0.12.0rc1", "0.11.1", True),
        ("0.11.1", "0.11.1.dev3", False),
    ],
)
def test_newer_compares_release_numbers(latest: str, current: str, *, newer: bool) -> None:
    assert PyPI.newer(latest, current) is newer


def test_latest_reads_the_version_from_pypi(monkeypatch: pytest.MonkeyPatch) -> None:
    body = io.BytesIO(json.dumps({"info": {"version": "0.12.0"}}).encode())
    monkeypatch.setattr(install_module.urllib.request, "urlopen", lambda *_a, **_k: body)

    assert PyPI.latest() == "0.12.0"


def test_latest_refuses_an_answer_without_a_version(monkeypatch: pytest.MonkeyPatch) -> None:
    body = io.BytesIO(json.dumps({"info": {}}).encode())
    monkeypatch.setattr(install_module.urllib.request, "urlopen", lambda *_a, **_k: body)

    with pytest.raises(TypeError):
        PyPI.latest()


# Self-upgrade


class Launches:
    """Records helper command lines instead of opening a window."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, command: Sequence[str]) -> None:
        self.commands.append(list(command))


def upgrade(
    install: Install,
    *,
    latest: str = "0.12.0",
    uv: str | None = "C:/uv/uv.exe",
    launches: Launches | None = None,
) -> tuple[SelfUpgrade, Launches]:
    record = launches or Launches()
    return (
        SelfUpgrade(install, "0.11.1", latest=lambda: latest, uv=lambda: uv, launch=record),
        record,
    )


def test_a_newer_version_starts_the_helper_window(tool: ToolDir) -> None:
    runner, launches = upgrade(tool.install)

    result = runner.run()

    assert result.ok
    assert result.lines == [
        "Upgrading WinGBay 0.11.1 to 0.12.0 in a new window.",
        "It waits for every WinGBay window to close, then upgrades and reopens WinGBay.",
    ]
    [command] = launches.commands
    script = Path(command[command.index("-File") + 1])
    assert script.name == HELPER
    assert not script.is_relative_to(tool.prefix), "the helper runs outside the replaced folder"
    assert command[command.index("-ToolDir") + 1] == str(tool.prefix)
    assert command[command.index("-To") + 1] == "0.12.0"
    launchers = command[command.index("-Launchers") + 1].split("|")
    assert launchers == [str(tool.bin / "wgb.exe"), str(tool.bin / "wingbay.exe")]


def test_the_helper_is_a_readable_script(tool: ToolDir) -> None:
    runner, launches = upgrade(tool.install)

    runner.run()

    [command] = launches.commands
    assert "-EncodedCommand" not in command
    assert Path(command[0]).name == "powershell.exe"
    copied = Path(command[command.index("-File") + 1]).read_bytes()
    assert copied == resources.files("wingbay.resources").joinpath(HELPER).read_bytes()


def test_the_newest_version_does_nothing(tool: ToolDir) -> None:
    runner, launches = upgrade(tool.install, latest="0.11.1")

    result = runner.run()

    assert result.ok
    assert result.lines == ["WinGBay 0.11.1 is the newest version."]
    assert launches.commands == []


def test_the_newest_version_still_reports_broken_commands(tool: ToolDir) -> None:
    (tool.bin / "wgb.exe").unlink()
    runner, launches = upgrade(tool.install, latest="0.11.1")

    result = runner.run()

    assert not result.ok
    assert result.lines[-1].endswith(REPAIR)
    assert launches.commands == []


def test_another_installer_gets_its_own_command(tmp_path: Path) -> None:
    prefix = tmp_path / "pipx" / "venvs" / "wingbay"
    runner, launches = upgrade(Install(prefix, prefix / "wingbay"))

    result = runner.run()

    assert not result.ok
    assert result.lines == [
        "WinGBay is installed as a pipx; it cannot upgrade itself.",
        "Close WinGBay, then run: pipx upgrade wingbay",
    ]
    assert launches.commands == []


def test_an_unreachable_pypi_changes_nothing(tool: ToolDir) -> None:
    def offline() -> str:
        raise OSError("no network")

    launches = Launches()
    runner = SelfUpgrade(tool.install, "0.11.1", latest=offline, launch=launches)

    result = runner.run()

    assert not result.ok
    assert result.lines == ["Cannot check PyPI for a newer version: no network"]
    assert launches.commands == []


def test_a_missing_uv_gets_the_command_to_run(tool: ToolDir) -> None:
    runner, launches = upgrade(tool.install, uv=None)

    result = runner.run()

    assert not result.ok
    assert result.lines == [
        "uv is not on PATH.",
        "Close WinGBay, then run: uv tool upgrade wingbay",
    ]
    assert launches.commands == []


def test_the_helper_opens_in_its_own_window(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[tuple[list[str], int]] = []

    def popen(command: list[str], *, creationflags: int, close_fds: bool) -> None:
        assert close_fds
        started.append((command, creationflags))

    monkeypatch.setattr(install_module.subprocess, "Popen", popen)
    monkeypatch.setattr(install_module.sys, "platform", "win32")

    SelfUpgrade._start(["powershell.exe", "-File", "x.ps1"])

    assert started == [(["powershell.exe", "-File", "x.ps1"], install_module.CREATE_NEW_CONSOLE)]


# Doctor, startup, and the CLI


def test_doctor_warns_about_a_broken_command(tool: ToolDir) -> None:
    (tool.bin / "wingbay.exe").unlink()

    check = Backends.commands_check(tool.install)

    assert check.ok, "a broken command warns; doctor still passes"
    assert check.warn
    assert check.detail.endswith(REPAIR)


def test_doctor_passes_intact_commands(tool: ToolDir) -> None:
    check = Backends.commands_check(tool.install)

    assert (check.ok, check.warn, check.detail) == (True, False, "Intact")


def test_doctor_does_not_check_other_installs(tmp_path: Path) -> None:
    check = Backends.commands_check(Install(tmp_path / ".venv", tmp_path / "src" / "wingbay"))

    assert check.detail == "Not Checked (a source checkout install)"


def test_startup_shows_settings_and_commands_as_separate_popups(
    tool: ToolDir, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tool.bin / "wgb.exe").unlink()
    monkeypatch.setattr("wingbay.__main__.Install", lambda: tool.install)
    service = PackageService(FakeCatalog(FakeWorld.generate(1)), FakeRunner(FakeWorld.generate(1)))
    settings = Settings(warnings=("theme must be one of", "unknown key"))

    notices = Application._notices(settings, Backend(service))

    assert notices[0] == "theme must be one of\nunknown key"
    assert notices[1].startswith("The wgb command is missing")
    assert notices[1].endswith(REPAIR)


def test_the_demo_skips_the_command_check(tool: ToolDir, monkeypatch: pytest.MonkeyPatch) -> None:
    (tool.bin / "wgb.exe").unlink()
    monkeypatch.setattr("wingbay.__main__.Install", lambda: tool.install)
    service = PackageService(FakeCatalog(FakeWorld.generate(1)), FakeRunner(FakeWorld.generate(1)))

    assert Application._notices(Settings(), Backend(service, demo=True)) == []


def cli_with(
    self_upgrade: Callable[[], tuple[list[str], bool]] | None,
) -> tuple[Cli, io.StringIO, io.StringIO]:
    out, err = io.StringIO(), io.StringIO()
    service = PackageService(FakeCatalog(FakeWorld.generate(1)), FakeRunner(FakeWorld.generate(1)))
    return Cli(service, out=out, err=err, self_upgrade=self_upgrade), out, err


def test_self_upgrade_prints_what_it_started() -> None:
    cli, out, _err = cli_with(lambda: (["Upgrading."], True))

    assert cli.run(Parser.build().parse_args(["self-upgrade"])) is ExitCode.OK
    assert out.getvalue() == "Upgrading.\n"


def test_self_upgrade_failure_goes_to_stderr_and_exits_one() -> None:
    cli, _out, err = cli_with(lambda: (["Cannot check PyPI."], False))

    assert cli.run(Parser.build().parse_args(["self-upgrade"])) is ExitCode.ERROR
    assert "Cannot check PyPI." in err.getvalue()


def test_self_upgrade_without_an_installer_says_so() -> None:
    cli, _out, err = cli_with(None)

    assert cli.run(Parser.build().parse_args(["self-upgrade"])) is ExitCode.ERROR
    assert "cannot upgrade itself" in err.getvalue()


def test_upgrade_without_ids_points_to_self_upgrade() -> None:
    cli, out, _err = cli_with(None)

    assert cli.run(Parser.build().parse_args(["upgrade"])) is ExitCode.OK
    assert out.getvalue() == "Nothing to do. To upgrade WinGBay itself, run: wgb self-upgrade\n"


def test_upgrade_keeps_its_package_meaning() -> None:
    args = Parser.build().parse_args(["upgrade", "Vendor.Tool"])

    assert args.command == "upgrade"
    assert args.ids == ["Vendor.Tool"]
