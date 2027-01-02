"""Reading the WinGet settings and policies that let a flag skip a safety check."""

from __future__ import annotations

import json
import subprocess

import pytest

from wingbay.risks import (
    RiskySetting,
    SettingsUnreadableError,
    WingetSettingsProbe,
    winget_settings,
)
from wingbay.risks.winget_settings import RISKS

SETTINGS = [setting for setting, _policy, _flag, _allows in RISKS]
POLICIES = [policy for _setting, policy, _flag, _allows in RISKS]


def exported(**settings: bool) -> str:
    return json.dumps({"adminSettings": settings, "userSettingsFile": "settings.json"})


def risky(output: str | None, *policies: str) -> tuple[RiskySetting, ...]:
    return WingetSettingsProbe(lambda: output, lambda name: name in policies).risky()


def test_safe_settings_are_not_risky() -> None:
    assert risky(exported(**dict.fromkeys(SETTINGS, False), ProxyCommandLineOptions=True)) == ()


@pytest.mark.parametrize("name", SETTINGS)
def test_a_risky_setting_names_its_flag_and_fix(name: str) -> None:
    (found,) = risky(exported(**{name: True}))

    assert found.name == name
    assert found.flag.startswith("--")
    assert f"winget settings --disable {name}" in found.fix


@pytest.mark.parametrize("name", POLICIES)
def test_a_risky_policy_points_to_group_policy(name: str) -> None:
    (found,) = risky(exported(), name)

    assert found.name == name
    assert "Group Policy" in found.fix


def test_a_policy_and_its_setting_are_both_listed() -> None:
    found = risky(exported(LocalManifestFiles=True), "EnableLocalManifestFiles")

    assert [f.name for f in found] == ["EnableLocalManifestFiles", "LocalManifestFiles"]


@pytest.mark.parametrize("output", ["", "not json", "[]", '{"adminSettings": []}'])
def test_settings_in_an_unknown_form_are_not_risky(output: str) -> None:
    assert risky(output) == ()


def test_unreadable_settings_say_so_and_keep_the_policies() -> None:
    with pytest.raises(SettingsUnreadableError) as raised:
        risky(None, "EnableHashOverride")

    assert [risk.name for risk in raised.value.found] == ["EnableHashOverride"]


def test_a_failed_export_is_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(winget_settings.shutil, "which", lambda _name: "winget.exe")
    monkeypatch.setattr(
        winget_settings.subprocess,
        "run",
        lambda args, **_options: subprocess.CompletedProcess(args, 1, b"{}", b""),
    )

    assert WingetSettingsProbe.exported_settings() is None


def test_settings_are_read_with_winget(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def run(args: list[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, b" {} \r\n", b"")

    monkeypatch.setattr(winget_settings.shutil, "which", lambda _name: "winget.exe")
    monkeypatch.setattr(winget_settings.subprocess, "run", run)

    assert WingetSettingsProbe.exported_settings() == "{}"
    assert calls == [["winget.exe", "settings", "export"]]


def test_a_missing_or_stuck_winget_reads_as_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    def stuck(*_args: object, **_options: object) -> None:
        raise subprocess.TimeoutExpired("winget", 1)

    monkeypatch.setattr(winget_settings.shutil, "which", lambda _name: None)
    assert WingetSettingsProbe.exported_settings() is None
    monkeypatch.setattr(winget_settings.shutil, "which", lambda _name: "winget.exe")
    monkeypatch.setattr(winget_settings.subprocess, "run", stuck)
    assert WingetSettingsProbe.exported_settings() is None


def test_an_unset_policy_is_off() -> None:
    assert not WingetSettingsProbe.policy_enabled("WingbayNoSuchPolicy")
