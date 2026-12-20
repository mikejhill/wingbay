"""Rules duplicated in Python and PowerShell must agree."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from wingbay.backend.winget_settings import RISKS
from wingbay.elevation import protocol
from wingbay.models import ExitCodes

RESOURCES = Path(__file__).resolve().parents[2] / "src" / "wingbay" / "resources"
BROKER = (RESOURCES / "broker.ps1").read_text(encoding="utf-8")


def ps_block(name: str) -> str:
    """Return the body of a static array named ``name`` in broker.ps1."""
    match = re.search(rf"\${name}\s*=\s*@\((.*?)\)", BROKER, flags=re.S)
    assert match is not None, f"broker.ps1 has no ${name} array"
    return str(match.group(1))


def as_python(pattern: str) -> str:
    """Translate .NET's end-of-string anchor to Python's."""
    return pattern.removesuffix(r"\z") + r"\Z"


def ps_string(name: str) -> str:
    """Return a single-quoted static string named ``name`` in broker.ps1."""
    match = re.search(rf"\${name}\s*=\s*'([^']*)'", BROKER)
    assert match is not None, f"broker.ps1 has no ${name} string"
    return str(match.group(1))


def test_reboot_codes_match() -> None:
    body = re.sub(r"#[^\n]*", "", ps_block("RebootCodes"))
    codes = {int(n) & 0xFFFFFFFF for n in re.findall(r"-?\d+", body)}

    assert codes == set(ExitCodes.REBOOT_SUCCESS)


def test_id_pattern_matches() -> None:
    assert as_python(ps_string("IdPattern")) == protocol.ID_PATTERN.pattern


def test_version_pattern_matches() -> None:
    assert as_python(ps_string("VersionPattern")) == protocol.VERSION_PATTERN.pattern


def test_source_pattern_matches() -> None:
    assert as_python(ps_string("SourcePattern")) == protocol.SOURCE_PATTERN.pattern


def test_protocol_version_matches() -> None:
    match = re.search(r"\$ProtocolVersion\s*=\s*(\d+)", BROKER)

    assert match is not None
    assert int(match.group(1)) == protocol.PROTOCOL_VERSION


def test_plan_limits_match() -> None:
    for ps_name, value in (("MaxItems", protocol.MAX_ITEMS), ("MaxSeq", protocol.MAX_SEQ)):
        match = re.search(rf"\${ps_name}\s*=\s*(\d+)", BROKER)
        assert match is not None, ps_name
        assert int(match.group(1)) == value, ps_name


@pytest.mark.parametrize("flag", [flag for _setting, _policy, flag, _allows in RISKS])
def test_the_broker_forbids_every_flag_a_risky_setting_allows(flag: str) -> None:
    # The broker runs with these settings on (ADR-0018) only because it never passes the flag.
    assert flag in re.findall(r"'([^']+)'", ps_block("ForbiddenFlags"))
