"""Wingbay's own install: its kind, launcher checks, and versions (ADR-0020)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from tests.support.tool_dir import ToolDir
from wingbay.__main__ import Application, Backend, Backends
from wingbay.cli import Parser
from wingbay.demo import FakeCatalog, FakeRunner, FakeWorld
from wingbay.runs import PackageService
from wingbay.self_upgrade import Install, InstallKind
from wingbay.self_upgrade import install as install_module
from wingbay.self_upgrade.install import REPAIR, PyPI
from wingbay.settings import Settings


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
    assert install.upgrade_hint() == "Close Wingbay, then run git pull and uv sync in the checkout."


@pytest.mark.parametrize(
    ("kind_dir", "command"),
    [("uv", REPAIR), ("pipx", "pipx upgrade wingbay")],
)
def test_the_upgrade_hint_names_the_installer(tmp_path: Path, kind_dir: str, command: str) -> None:
    if kind_dir == "uv":
        install = ToolDir(tmp_path).install
    else:
        prefix = tmp_path / "pipx" / "venvs" / "wingbay"
        install = Install(prefix, prefix / "wingbay")

    assert install.upgrade_hint() == f"Close Wingbay, then run: {command}"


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
        f"To repair it, close Wingbay, then run: {REPAIR}",
    ]


def test_a_stale_launcher_is_reported_with_the_repair(tool: ToolDir) -> None:
    (tool.bin / "wgb.exe").write_bytes(b"MZ an older launcher")

    problems = tool.install.problems()

    assert problems[0] == f"The wgb command in {tool.bin} is out of date."
    assert problems[-1].endswith(REPAIR)


def test_the_repair_is_the_command_verified_to_restore_launchers() -> None:
    assert REPAIR == "uv tool install wingbay@latest --force"


def test_a_launcher_without_its_source_copy_is_not_guessed_at(tool: ToolDir) -> None:
    (tool.prefix / "Scripts" / "wgb.exe").unlink()

    assert tool.install.problems() == []


@pytest.mark.parametrize(
    ("specifier", "pinned"),
    [("==0.11.1", "0.11.1"), ("==0.11.*", None), ("<0.12", None), ("==0.11.1,<1", None)],
)
def test_only_an_exact_version_is_a_pin(tool: ToolDir, specifier: str, pinned: str | None) -> None:
    tool.require(specifier)

    assert tool.install.pinned() == pinned


def test_clearing_a_pin_keeps_the_rest_of_the_receipt(tool: ToolDir) -> None:
    tool.require("==0.11.1")
    before = tool.receipt.read_text(encoding="utf-8")

    tool.install.unpin()

    after = tool.receipt.read_text(encoding="utf-8")
    assert after == before.replace(', specifier = "==0.11.1"', "")
    assert '{ name = "contoso", specifier = "==1.0" }' in after
    assert [path.name for path in tool.prefix.glob("uv-receipt*")] == ["uv-receipt.toml"]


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


def test_startup_deletes_a_launcher_an_upgrade_moved_aside(
    tool: ToolDir, monkeypatch: pytest.MonkeyPatch
) -> None:
    aside = tool.bin / "wgb.exe.123.old"
    aside.write_bytes(b"MZ the version before")
    monkeypatch.setattr("wingbay.__main__.Install", lambda: tool.install)
    service = PackageService(FakeCatalog(FakeWorld.generate(1)), FakeRunner(FakeWorld.generate(1)))

    assert Application._notices(Settings(), Backend(service)) == []
    assert not aside.exists()


def test_the_demo_skips_the_command_check(tool: ToolDir, monkeypatch: pytest.MonkeyPatch) -> None:
    (tool.bin / "wgb.exe").unlink()
    monkeypatch.setattr("wingbay.__main__.Install", lambda: tool.install)
    service = PackageService(FakeCatalog(FakeWorld.generate(1)), FakeRunner(FakeWorld.generate(1)))

    assert Application._notices(Settings(), Backend(service, demo=True)) == []


def test_upgrade_keeps_its_package_meaning() -> None:
    args = Parser.build().parse_args(["upgrade", "Vendor.Tool"])

    assert args.command == "upgrade"
    assert args.ids == ["Vendor.Tool"]
