"""The history: entries, the JSON Lines file, and what a run records."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from wingbay.backend.fake import (
    FakeBrokerGateway,
    FakeCatalog,
    FakePins,
    FakeRunner,
    FakeWorld,
    MemoryHistory,
)
from wingbay.backend.history import HistoryFile
from wingbay.config import SettingsLoader
from wingbay.core.history import HistoryEntry
from wingbay.core.planner import Request
from wingbay.core.ports import CancelToken
from wingbay.core.service import PackageService
from wingbay.exceptions import ConfigurationError
from wingbay.packages import Action
from wingbay.paths import AppPaths

NOON = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def entry(  # noqa: PLR0913 - one keyword per field a test changes
    package_id: str = "Contoso.Tool",
    status: str = "succeeded",
    *,
    exit_code: int | None = None,
    route: str = "user",
    seconds: float | None = None,
    time: str = "2026-12-20T12:00:00+00:00",
) -> HistoryEntry:
    return HistoryEntry(
        time=time,
        action="upgrade",
        package_id=package_id,
        name="Contoso Tool",
        from_version="1.0",
        to_version="1.1",
        route=route,
        status=status,
        exit_code=exit_code,
        seconds=seconds,
    )


def test_the_file_lives_in_the_xdg_state_folder(tmp_path: Path) -> None:
    paths = AppPaths.resolve({"XDG_STATE_HOME": str(tmp_path)}, home=tmp_path / "home")

    assert paths.history_file == tmp_path / "wingbay" / "history.jsonl"
    assert AppPaths.resolve({}, home=tmp_path).history_file == (
        tmp_path / ".local" / "state" / "wingbay" / "history.jsonl"
    )


def test_entries_round_trip_oldest_first(tmp_path: Path) -> None:
    file = HistoryFile(tmp_path / "wingbay" / "history.jsonl")

    file.append([entry("A")])
    file.append([entry("B", status="failed", exit_code=-1978335189)])

    assert [e.package_id for e in file.entries()] == ["A", "B"]
    assert file.entries()[1].exit_code == -1978335189
    first = json.loads(file.path.read_text(encoding="utf-8").splitlines()[0])
    assert first["v"] == 1


def test_broken_and_newer_lines_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    HistoryFile(path).append([entry("A")])
    with path.open("a", encoding="utf-8") as file:
        file.write("not json\n")
        file.write(json.dumps({"v": 2, "package_id": "future"}) + "\n")
        file.write(json.dumps({"v": 1, "package_id": "half"}) + "\n")
        file.write("\n")

    assert [e.package_id for e in HistoryFile(path).entries()] == ["A"]


def test_a_missing_file_has_no_entries(tmp_path: Path) -> None:
    assert HistoryFile(tmp_path / "none.jsonl").entries() == []


def test_keep_trims_the_oldest(tmp_path: Path) -> None:
    file = HistoryFile(tmp_path / "history.jsonl", keep=2)

    file.append([entry("A"), entry("B")])
    file.append([entry("C")])

    assert [e.package_id for e in file.entries()] == ["B", "C"]


def test_cells_show_versions_route_result_and_duration() -> None:
    cells = entry(status="failed", exit_code=-1978335189, route="broker", seconds=125).cells()

    assert cells[0] == "2026-12-20 12:00"
    assert cells[1:5] == ("Upgrade", "Contoso Tool (Contoso.Tool)", "1.0 → 1.1", "Broker")
    assert cells[5].startswith("Failed: 0x8A15")
    assert cells[6] == "2m05s"
    assert entry(seconds=4).cells()[6] == "4s"
    assert entry(route="pins", time="later").cells()[4] == "Pin Store"


@pytest.mark.parametrize(
    ("status", "exit_code", "result"),
    [
        ("succeeded", None, "Succeeded"),
        ("succeeded", 1, "Succeeded"),
        ("failed", None, "Failed"),
        ("failed", 0, "Failed"),
    ],
)
def test_the_result_names_a_code_only_for_a_failure_that_has_one(
    status: str, exit_code: int | None, result: str
) -> None:
    assert entry(status=status, exit_code=exit_code).cells()[5] == result


@pytest.mark.parametrize(
    ("before", "after", "shown"),
    [(None, "1.1", "1.1"), ("1.0", None, "1.0"), ("", "1.1", "1.1"), (None, None, "")],
)
def test_unknown_versions_are_left_out(before: str | None, after: str | None, shown: str) -> None:
    changed = replace(entry(), from_version=before, to_version=after)

    assert changed.cells()[3] == shown


def test_a_step_that_never_ran_has_no_duration() -> None:
    assert entry(status="skipped", seconds=None).cells()[6] == ""


def test_a_route_from_a_newer_version_still_shows() -> None:
    assert entry(route="remote").cells()[4] == "Remote"


def test_matching_needs_every_word() -> None:
    assert entry().matches("contoso upgrade")
    assert not entry().matches("contoso failed")
    assert entry().matches("")


def service_with(history: MemoryHistory) -> tuple[PackageService, FakeWorld]:
    world = FakeWorld.generate(20)
    service = PackageService(
        FakeCatalog(world),
        FakeRunner(world),
        FakeBrokerGateway(world),
        pin_store=FakePins(world),
        history_store=history,
        clock=lambda: NOON,
    )
    return service, world


def test_a_run_records_each_step_with_its_route_and_log_folder() -> None:
    history = MemoryHistory()
    service, _world = service_with(history)
    targets = [p for p in service.installed() if p.is_upgradable and "Broken" not in p.id][:3]

    proposal = service.propose([Request(p, Action.UPGRADE) for p in targets])
    summary = service.run_queue(proposal, lambda _event: None, CancelToken())

    assert [e.package_id for e in history.saved] == [i.package.id for i in proposal.plan.items]
    for item, saved in zip(proposal.plan.items, history.saved, strict=True):
        assert saved.time == "2026-12-20T12:00:00+00:00"
        assert saved.action == "upgrade"
        assert saved.status == "succeeded"
        assert saved.from_version == item.package.installed_version
        assert saved.to_version == item.target_version
        expected = "broker" if item.seq in proposal.brokered else item.route.value
        assert saved.route == expected
        assert saved.seconds is not None
    assert summary.all_succeeded
    assert [e.package_id for e in service.history()] == list(
        reversed([e.package_id for e in history.saved])
    )


def test_a_history_that_cannot_be_written_only_warns() -> None:
    history = MemoryHistory()
    history.fail = True
    service, _world = service_with(history)
    target = next(p for p in service.installed() if p.is_upgradable and "Broken" not in p.id)

    summary = service.run_queue(
        service.propose([Request(target, Action.UPGRADE)]), lambda _event: None, CancelToken()
    )

    assert summary.all_succeeded
    assert any("history was not saved" in w for w in summary.warnings)


def test_without_a_store_there_is_no_history() -> None:
    world = FakeWorld.generate(5)
    assert PackageService(FakeCatalog(world), FakeRunner(world)).history() == []


@pytest.mark.parametrize("keep", ["10", -1, True])
def test_keep_must_be_a_whole_number(keep: object) -> None:
    text = f"[history]\nkeep = {json.dumps(keep)}\n"
    with pytest.raises(ConfigurationError, match=r"history\.keep"):
        SettingsLoader.parse(text)
