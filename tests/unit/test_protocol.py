"""Broker protocol: plan rules, shared vectors, framing, strict parsing, and fuzzing."""

from __future__ import annotations

import base64
import contextlib
import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.support.builders import ADMIN, item, package
from wingbay.broker import PlanRules
from wingbay.broker.core.errors import ProtocolError
from wingbay.broker.core.protocol import (
    MAX_CHUNK_BYTES,
    MAX_ITEMS,
    MAX_LINE_BYTES,
    Accepted,
    Failure,
    Hello,
    MessageParser,
    Outcome,
    OutputChunk,
    PlanEntry,
    ProgressNote,
    Rejected,
)
from wingbay.packages import Action, InstallerScope
from wingbay.planning import PlanItem

VECTORS = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures" / "protocol_vectors.json").read_text(
        encoding="utf-8"
    )
)
SHA = "ab" * 32


@pytest.mark.parametrize("vector", VECTORS["entries"], ids=lambda v: v["name"])
def test_shared_vectors(vector: dict[str, object]) -> None:
    rules = PlanRules(VECTORS["sources"])

    if vector["valid"]:
        rules.validate_entry(vector["entry"])
    else:
        with pytest.raises(ProtocolError):
            rules.validate_entry(vector["entry"])


def test_entry_for_maps_an_admin_item() -> None:
    plan_item = PlanItem(
        3, Action.UPGRADE, package(), ADMIN, target_version="2.0.0", scope=InstallerScope.SYSTEM
    )

    entry = PlanRules().entry_for(plan_item)

    assert entry == PlanEntry(3, "upgrade", "Contoso.Widget", "winget", "2.0.0", None), (
        "upgrades must leave the scope to WinGet: --scope machine rejects scope-less manifests"
    )


def test_entry_for_keeps_the_installed_scope_for_uninstall() -> None:
    plan_item = PlanItem(4, Action.UNINSTALL, package(), ADMIN, scope=InstallerScope.SYSTEM)

    entry = PlanRules().entry_for(plan_item)

    assert entry == PlanEntry(4, "uninstall", "Contoso.Widget", "winget", None, "machine")


@pytest.mark.parametrize(
    "plan_item",
    [
        item(1, pkg=package(source="msstore")),
        item(1, pkg=package(source=None)),
        item(1, pkg=package("ARP\\Machine\\X64\\Contoso")),
        item(1, pkg=package(), target="1.0 --force"),
    ],
    ids=["store", "local-only", "arp-id", "bad-version"],
)
def test_entry_for_skips_items_the_broker_may_not_run(plan_item: PlanItem) -> None:
    assert PlanRules().entry_for(plan_item) is None


def test_source_allowlist_is_case_insensitive() -> None:
    entry = PlanRules(["WinGet"]).entry_for(item(1, pkg=package(source="WINGET")))

    assert entry is not None
    assert entry.source == "winget"


def test_to_json_omits_absent_optional_fields() -> None:
    assert PlanEntry(1, "install", "Contoso.A", "winget").to_json() == {
        "seq": 1,
        "op": "install",
        "id": "Contoso.A",
        "source": "winget",
    }


def test_validate_plan_accepts_a_good_plan() -> None:
    raw = [PlanEntry(n, "upgrade", f"Contoso.P{n}", "winget").to_json() for n in (1, 2)]

    assert [e.seq for e in PlanRules().validate_plan(raw)] == [1, 2]


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ([], "non-empty"),
        ("plan", "non-empty"),
        ([PlanEntry(1, "upgrade", "Contoso.A", "winget").to_json()] * 2, "repeats"),
        (
            [PlanEntry(n + 1, "upgrade", "Contoso.A", "winget").to_json() for n in range(501)],
            "limit",
        ),
    ],
    ids=["empty", "not-a-list", "repeat", "too-many"],
)
def test_validate_plan_rejects_bad_plans(raw: object, message: str) -> None:
    with pytest.raises(ProtocolError, match=message):
        PlanRules().validate_plan(raw)


def test_plan_limit_constant() -> None:
    assert MAX_ITEMS == 500


def test_messages_are_compact_framed_ascii() -> None:
    data = MessageParser.run_message(7)

    assert data == b'{"type":"run","seq":7}\n'


def test_oversized_messages_are_refused() -> None:
    entries = [PlanEntry(1, "upgrade", "C" + "x" * 127, "winget")] * 500

    with pytest.raises(ProtocolError, match="limit"):
        MessageParser.plan_message(entries)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ({"type": "hello", "protocol": 1, "sha256": SHA}, Hello(1, SHA)),
        ({"type": "accepted", "seqs": [1, 3]}, Accepted((1, 3))),
        ({"type": "rejected", "reason": "no"}, Rejected("no")),
        ({"type": "progress", "seq": 2, "status": "running"}, ProgressNote(2, "running")),
        (
            {
                "type": "result",
                "seq": 2,
                "exitCode": -1,
                "hresult": 0,
                "rebootRequired": False,
            },
            Outcome(2, -1, 0, False),
        ),
        ({"type": "output", "seq": 2, "data": "aGk="}, OutputChunk(2, b"hi")),
        ({"type": "error", "reason": "parent exited"}, Failure("parent exited")),
    ],
)
def test_decode_known_messages(line: dict[str, object], expected: object) -> None:
    assert MessageParser.decode(json.dumps(line).encode()) == expected


@pytest.mark.parametrize(
    "line",
    [
        b"not json",
        b"\xff\xfe",
        b"[1, 2]",
        b'{"type": "shell"}',
        b'{"type": "hello", "protocol": 1}',
        b'{"type": "hello", "protocol": 1, "sha256": "' + SHA.encode() + b'", "extra": 1}',
        b'{"type": "hello", "protocol": true, "sha256": "' + SHA.encode() + b'"}',
        b'{"type": "hello", "protocol": 1, "sha256": "' + SHA.upper().encode() + b'"}',
        b'{"type": "accepted", "seqs": [1, 1]}',
        b'{"type": "accepted", "seqs": "1"}',
        b'{"type": "progress", "seq": 1, "status": "installing"}',
        b'{"type": "result", "seq": 1, "exitCode": 0, "hresult": 0, "rebootRequired": 0}',
        (
            b'{"type": "result", "seq": 1, "exitCode": 99999999999, "hresult": 0, '
            b'"rebootRequired": false}'
        ),
        b'{"type": "result", "seq": 1, "exitCode": 0, "hresult": 0}',
        (
            b'{"type": "result", "seq": 1, "exitCode": 0, "hresult": 0, "rebootRequired": false, '
            b'"output": ""}'
        ),
        b'{"type": "output", "seq": 1, "data": 5}',
        b'{"type": "output", "seq": 1, "data": "not base64!"}',
        b'{"type": "output", "seq": 1, "data": "aGk"}',
        b'{"type": "output", "seq": 1, "data": ""}',
        b'{"type": "output", "seq": 0, "data": "aGk="}',
        b'{"type": "output", "seq": 1}',
        b'{"type": "error", "reason": 5}',
    ],
)
def test_decode_rejects_anything_unexpected(line: bytes) -> None:
    with pytest.raises(ProtocolError):
        MessageParser.decode(line)


def test_decode_rejects_oversized_lines() -> None:
    with pytest.raises(ProtocolError, match="line limit"):
        MessageParser.decode(b" " * (MAX_LINE_BYTES + 1))


def test_reasons_are_truncated() -> None:
    message = MessageParser.decode(json.dumps({"type": "error", "reason": "x" * 900}).encode())

    assert isinstance(message, Failure)
    assert len(message.reason) == 500


@given(st.binary(max_size=512))
def test_decode_never_crashes_on_noise(line: bytes) -> None:
    with contextlib.suppress(ProtocolError):
        MessageParser.decode(line)


JSON_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=20),
    lambda children: (
        st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=8), children, max_size=4)
    ),
    max_leaves=12,
)


@given(st.dictionaries(st.sampled_from(["seq", "op", "id", "source", "version", "scope", "x"]),
                       JSON_VALUES, max_size=7))  # fmt: skip
def test_validate_entry_accepts_only_well_formed_entries(raw: dict[str, object]) -> None:
    try:
        entry = PlanRules().validate_entry(raw)
    except ProtocolError:
        return
    assert set(raw) <= {"seq", "op", "id", "source", "version", "scope"}
    assert entry.op in {"install", "upgrade", "uninstall"}
    assert "\n" not in entry.id


def test_decode_accepts_a_full_chunk_and_refuses_a_larger_one() -> None:
    full = base64.b64encode(b"x" * MAX_CHUNK_BYTES).decode()
    over = base64.b64encode(b"x" * (MAX_CHUNK_BYTES + 3)).decode()

    chunk = MessageParser.decode(json.dumps({"type": "output", "seq": 1, "data": full}).encode())

    assert chunk == OutputChunk(1, b"x" * MAX_CHUNK_BYTES)
    with pytest.raises(ProtocolError):
        MessageParser.decode(json.dumps({"type": "output", "seq": 1, "data": over}).encode())
