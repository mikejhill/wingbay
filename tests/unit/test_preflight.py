"""The unelevated checks that predict whether the broker refuses a run."""

from __future__ import annotations

import json
import subprocess

import pytest

from wingbay.core.ports import BrokerProblem
from wingbay.elevation import preflight
from wingbay.elevation.preflight import UNSAFE_POLICIES, UNSAFE_SETTINGS, BrokerPreflight


def exported(**settings: bool) -> str:
    return json.dumps({"adminSettings": settings, "userSettingsFile": "settings.json"})


def check(output: str | None, *policies: str) -> BrokerProblem | None:
    return BrokerPreflight(lambda: output, lambda name: name in policies).problem()


def test_safe_settings_give_no_problem() -> None:
    assert (
        check(exported(**dict.fromkeys(UNSAFE_SETTINGS, False), ProxyCommandLineOptions=True))
        is None
    )


@pytest.mark.parametrize("name", UNSAFE_SETTINGS)
def test_an_unsafe_setting_is_named_with_its_fix(name: str) -> None:
    problem = check(exported(**{name: True}))

    assert problem is not None
    assert name in problem.reason
    assert f"winget settings --disable {name}" in problem.fix


@pytest.mark.parametrize("name", UNSAFE_POLICIES)
def test_an_unsafe_policy_is_named(name: str) -> None:
    problem = check(exported(), name)

    assert problem is not None
    assert name in problem.reason


@pytest.mark.parametrize("output", [None, "", "not json", "[]", '{"adminSettings": []}'])
def test_unreadable_settings_leave_the_decision_to_the_broker(output: str | None) -> None:
    assert check(output) is None


def test_settings_are_read_with_winget(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def run(args: list[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, b" {} \r\n", b"")

    monkeypatch.setattr(preflight.shutil, "which", lambda _name: "winget.exe")
    monkeypatch.setattr(preflight.subprocess, "run", run)

    assert BrokerPreflight.exported_settings() == "{}"
    assert calls == [["winget.exe", "settings", "export"]]


def test_a_missing_or_stuck_winget_reads_as_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    def stuck(*_args: object, **_options: object) -> None:
        raise subprocess.TimeoutExpired("winget", 1)

    monkeypatch.setattr(preflight.shutil, "which", lambda _name: None)
    assert BrokerPreflight.exported_settings() is None
    monkeypatch.setattr(preflight.shutil, "which", lambda _name: "winget.exe")
    monkeypatch.setattr(preflight.subprocess, "run", stuck)
    assert BrokerPreflight.exported_settings() is None


def test_an_unset_policy_is_off() -> None:
    assert not BrokerPreflight.policy_enabled("WinGBayNoSuchPolicy")
