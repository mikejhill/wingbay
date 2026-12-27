"""Value objects: parsing, package states, plans, summaries, text, and exit codes."""

from __future__ import annotations

import pytest

from tests.support.builders import ADMIN, item, package
from wingbay.models import ItemResult, ItemStatus, RunSummary
from wingbay.packages import (
    Action,
    ElevationRequirement,
    InstallerFacts,
    InstallerScope,
    InstallerType,
    Package,
)
from wingbay.planning import Plan, Privilege, Route
from wingbay.planning.models import RouteDecision, RouteReason
from wingbay.shared import DisplayText, ExitCodes


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("System", InstallerScope.SYSTEM),
        ("machine", InstallerScope.SYSTEM),
        ("USER", InstallerScope.USER),
        (" user ", InstallerScope.USER),
        ("", InstallerScope.UNKNOWN),
        (None, InstallerScope.UNKNOWN),
        ("galaxy", InstallerScope.UNKNOWN),
    ],
)
def test_scope_parsing(text: str | None, expected: InstallerScope) -> None:
    assert InstallerScope.parse(text) is expected


def test_cli_scope_values() -> None:
    assert [s.cli_value for s in InstallerScope] == [None, "user", "machine"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [("ElevatesSelf", ElevationRequirement.ELEVATES_SELF), ("nope", ElevationRequirement.UNKNOWN)],
)
def test_elevation_parsing(text: str, expected: ElevationRequirement) -> None:
    assert ElevationRequirement.parse(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"), [("msi", InstallerType.MSI), ("MSStore", InstallerType.MSSTORE)]
)
def test_installer_type_parsing(text: str, expected: InstallerType) -> None:
    assert InstallerType.parse(text) is expected


def test_effective_type_uses_the_nested_installer_of_a_zip() -> None:
    zipped = InstallerFacts(installer_type=InstallerType.ZIP, nested_type=InstallerType.MSI)
    bare = InstallerFacts(installer_type=InstallerType.ZIP)

    assert (zipped.effective_type, bare.effective_type) == (InstallerType.MSI, InstallerType.ZIP)


def test_package_states() -> None:
    assert package().is_upgradable
    assert not package(available=None).is_upgradable
    assert not package(installed=None).is_installed
    assert package(source=None).is_local_only


@pytest.mark.parametrize("version", ["Unknown", "< 1.2", "> 3", "", "  "])
def test_unknown_versions(version: str) -> None:
    assert package(installed=version).has_unknown_version


def test_known_and_missing_versions_are_not_unknown() -> None:
    assert not package(installed="1.0").has_unknown_version
    assert not package(installed=None).has_unknown_version


def test_package_needs_an_id() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        Package("  ", "Nameless")


def test_plan_requires_unique_increasing_seqs() -> None:
    with pytest.raises(ValueError, match="unique and increasing"):
        Plan((item(2), item(1)))


def test_plan_groups_and_counts() -> None:
    plan = Plan(
        (
            item(1),
            item(2, decision=ADMIN),
            item(3, action=Action.UNINSTALL, decision=ADMIN, target=None),
        )
    )

    assert len(plan.admin_items) == 2
    assert plan.has_uninstall
    assert list(plan.by_action()) == [Action.UPGRADE, Action.UNINSTALL]
    assert plan.expected_prompts(brokered=2) == 1
    assert plan.expected_prompts(brokered=1) == 2
    assert plan.expected_prompts() == 2


def test_plan_without_admin_items_never_prompts() -> None:
    assert Plan((item(1),)).expected_prompts() == 0
    assert Plan().is_empty


def test_summary_counts_and_flags() -> None:
    summary = RunSummary(Plan((item(1), item(2), item(3))))
    summary.record(ItemResult(1, ItemStatus.SUCCEEDED, reboot_required=True))
    summary.record(ItemResult(2, ItemStatus.FAILED, message="boom"))
    summary.record(ItemResult(3, ItemStatus.SKIPPED))

    assert summary.count(ItemStatus.SUCCEEDED) == 1
    assert [i.seq for i in summary.failed] == [2]
    assert summary.reboot_required
    assert not summary.all_succeeded


def test_summary_rejects_non_final_results() -> None:
    summary = RunSummary(Plan((item(1),)))

    with pytest.raises(ValueError, match="final"):
        summary.record(ItemResult(1, ItemStatus.RUNNING))


def test_status_finality() -> None:
    assert [s.is_final for s in ItemStatus] == [False, False, True, True, True]


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("plain", "plain"),
        ("red\x1b[31mtext\x1b[0m", "redtext"),
        ("title\x1b]0;owned\x07done", "titledone"),
        ("bell\x07and\x00nul", "bellandnul"),
        ("tab\tand\nnewline", "tab\tand\nnewline"),
        ("c1\x9bcontrol", "c1control"),
    ],
)
def test_display_text_strips_controls_and_escapes(raw: str, clean: str) -> None:
    assert DisplayText.clean(raw) == clean


def test_display_text_caps_length() -> None:
    assert DisplayText.clean("x" * 50, limit=10) == "x" * 9 + "…"


@pytest.mark.parametrize(
    ("code", "success", "reboot"),
    [
        (0, True, False),
        (3010, True, True),
        (1641, True, True),
        (-1978334967, True, True),
        (0x8A15010B, True, True),
        (0x8A15010A, False, False),
        (1603, False, False),
    ],
)
def test_exit_code_classes(code: int, success: bool, reboot: bool) -> None:
    assert (ExitCodes.is_success(code), ExitCodes.needs_reboot(code)) == (success, reboot)


@pytest.mark.parametrize(
    ("code", "text"),
    [
        (1603, "1603"),
        (-1978335189, "0x8A15002B (no applicable upgrade)"),
        (3010, "3010 (restart required to finish)"),
    ],
)
def test_exit_code_descriptions(code: int, text: str) -> None:
    assert ExitCodes.describe(code) == text


@pytest.mark.parametrize(
    ("decision", "expected"),
    [
        (RouteDecision(Route.ADMIN, RouteReason.ELEVATION_REQUIRED), Privilege.ADMIN),
        (RouteDecision(Route.USER, RouteReason.USER_SCOPE), Privilege.USER),
        (
            RouteDecision(Route.USER, RouteReason.UNKNOWN_DEFAULT, may_prompt=True),
            Privilege.MAY_PROMPT,
        ),
        (
            RouteDecision(Route.USER, RouteReason.UNKNOWN_ASK, needs_choice=True),
            Privilege.MAY_PROMPT,
        ),
        (
            RouteDecision(Route.USER, RouteReason.NO_INSTALLER, can_promote=False, blocked=True),
            Privilege.UNKNOWN,
        ),
    ],
)
def test_privilege_summarizes_a_route(decision: RouteDecision, expected: Privilege) -> None:
    assert Privilege.of(decision) is expected
