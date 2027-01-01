"""The plain winget command shown and copied for each item."""

from __future__ import annotations

import pytest

from tests.support.builders import item, package
from wingbay.packages import Action, InstallerScope
from wingbay.planning import PlanItem, WingetCommand
from wingbay.shared import CommandLine


def test_upgrade_pins_the_planned_version_and_source() -> None:
    upgrade = item(pkg=package("Contoso.Widget"), target="2.0.0")

    assert WingetCommand.text(upgrade) == (
        "winget upgrade --exact --id Contoso.Widget --version 2.0.0 --source winget"
    )


def test_uninstall_keeps_the_installed_scope() -> None:
    planned = item(action=Action.UNINSTALL, pkg=package("Contoso.Widget"), target=None)
    scoped = PlanItem(
        planned.seq,
        planned.action,
        planned.package,
        planned.decision,
        None,
        InstallerScope.SYSTEM,
    )

    assert WingetCommand.arguments(scoped)[-2:] == ["--scope", "machine"]


def test_upgrade_never_passes_a_scope() -> None:
    planned = item(pkg=package("Contoso.Widget"))
    scoped = PlanItem(
        planned.seq,
        planned.action,
        planned.package,
        planned.decision,
        planned.target_version,
        InstallerScope.SYSTEM,
    )

    assert "--scope" not in WingetCommand.arguments(scoped)


def test_a_package_without_a_source_leaves_source_out() -> None:
    install = item(action=Action.INSTALL, pkg=package("Contoso.Widget", source=None), target=None)

    assert WingetCommand.text(install) == "winget install --exact --id Contoso.Widget"


@pytest.mark.parametrize(
    ("arg", "quoted"),
    [
        ("Contoso.Widget", "Contoso.Widget"),
        ("1.2.3-beta+4", "1.2.3-beta+4"),
        ("Contoso Widget", "'Contoso Widget'"),
        ("it's", "'it''s'"),
        ("a;b", "'a;b'"),
    ],
)
def test_arguments_are_quoted_for_powershell(arg: str, quoted: str) -> None:
    assert CommandLine.quote(arg) == quoted


def test_list_rows_use_the_available_version_for_upgrades() -> None:
    pkg = package("Contoso.Widget", available="3.1.0")

    assert "--version 3.1.0" in WingetCommand.for_row(Action.UPGRADE, pkg)
    assert "--version" not in WingetCommand.for_row(Action.UNINSTALL, pkg)


def test_a_run_adds_silent_and_agreement_flags_to_the_shown_command() -> None:
    upgrade = item(pkg=package("Contoso.Widget"), target="2.0.0")

    assert WingetCommand.run_arguments(upgrade, log="run.log") == [
        *WingetCommand.arguments(upgrade),
        "--silent",
        "--disable-interactivity",
        "--accept-source-agreements",
        "--accept-package-agreements",
        "--log",
        "run.log",
    ]


def test_an_uninstall_run_accepts_no_agreements() -> None:
    uninstall = item(action=Action.UNINSTALL, pkg=package("Contoso.Widget"), target=None)

    assert WingetCommand.run_arguments(uninstall) == [
        *WingetCommand.arguments(uninstall),
        "--silent",
        "--disable-interactivity",
    ]


def test_an_uninstall_of_one_version_names_it() -> None:
    uninstall = item(action=Action.UNINSTALL, pkg=package("Contoso.Widget"), target="1.0")

    assert WingetCommand.arguments(uninstall) == [
        "winget", "uninstall", "--exact", "--id", "Contoso.Widget", "--version", "1.0",
        "--source", "winget",
    ]  # fmt: skip
