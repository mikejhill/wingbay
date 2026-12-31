"""Pins: request rules, winget commands, the pin store, and the service."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

from tests.support import fake_winget
from tests.support.builders import package
from wingbay.demo import FakeCatalog, FakePins, FakeRunner, FakeWorld
from wingbay.pins import Pin, PinCommand, PinError, PinKind, PinRules, WingetPins
from wingbay.pins.winget_pins import NOT_ADDED, NOT_REMOVED, PinDatabase
from wingbay.runs import PackageService

WINGET_SOURCE = "Microsoft.Winget.Source_8wekyb3d8bbwe"


@pytest.mark.parametrize("text", ["1.2.*", "4.0.1", "1.*", "*", "2024.10.3-beta", " 1.2 "])
def test_gating_accepts_versions_and_trailing_wildcards(text: str) -> None:
    assert PinRules.check(package(), PinKind.GATING, text) == text.strip()


@pytest.mark.parametrize("text", ["", None, "1.**", "*.2", "1.2.* --force", "1;2", "-1", "1 2"])
def test_gating_rejects_anything_else(text: str | None) -> None:
    with pytest.raises(PinError, match="version range"):
        PinRules.check(package(), PinKind.GATING, text)


@pytest.mark.parametrize("kind", [PinKind.PINNING, PinKind.BLOCKING])
def test_pinning_and_blocking_take_no_version(kind: PinKind) -> None:
    assert PinRules.check(package(), kind, None) is None
    assert PinRules.check(package(), kind, " ") is None
    with pytest.raises(PinError, match="takes no version"):
        PinRules.check(package(), kind, "1.0")


@pytest.mark.parametrize(
    ("package_id", "source"),
    [
        ("--force", "winget"),
        ("Contoso Widget", "winget"),
        ("Contoso.Widget", "win get"),
        ("Contoso.Widget", "--source"),
    ],
)
def test_unsafe_ids_and_sources_are_refused(package_id: str, source: str) -> None:
    with pytest.raises(PinError):
        PinRules.check_package(package_id, source)


def test_pin_add_commands_per_kind() -> None:
    widget = package("Contoso.Widget")

    assert PinCommand.add(widget, PinKind.PINNING) == [
        "winget", "pin", "add", "--exact", "--id", "Contoso.Widget", "--source", "winget",
        "--force",
    ]  # fmt: skip
    assert PinCommand.add(widget, PinKind.BLOCKING)[-2:] == ["--blocking", "--force"]
    assert PinCommand.add(widget, PinKind.GATING, "1.2.*")[-3:] == [
        "--version",
        "1.2.*",
        "--force",
    ]


def test_a_package_without_a_source_is_pinned_as_installed() -> None:
    local = package("Contoso.Local", source=None)

    args = PinCommand.add(local, PinKind.PINNING)

    assert "--installed" in args
    assert "--source" not in args


def test_pin_remove_command() -> None:
    with_source = PinCommand.remove("Contoso.Widget", "msstore")
    without_source = PinCommand.remove("Contoso.Widget", None)

    assert with_source == [
        "winget", "pin", "remove", "--exact", "--id", "Contoso.Widget", "--source", "msstore",
    ]  # fmt: skip
    assert "--source" not in without_source


def pin_store(path: Path, rows: list[tuple[str, str, int, str]], major: str = "1") -> Path:
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE metadata (name TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL)")
        db.execute("INSERT INTO metadata VALUES ('majorVersion', ?)", (major,))
        db.execute(
            "CREATE TABLE pin (package_id TEXT NOT NULL, source_id TEXT NOT NULL, "
            "type INT64 NOT NULL, version TEXT NOT NULL)"
        )
        db.executemany("INSERT INTO pin VALUES (?, ?, ?, ?)", rows)
    return path


def test_the_store_maps_kinds_and_sources(tmp_path: Path) -> None:
    path = pin_store(
        tmp_path / "pinning.db",
        [
            ("Contoso.Pinned", WINGET_SOURCE, 2, ""),
            ("Contoso.Gated", "StoreEdgeFD", 3, "1.2.*"),
            ("Contoso.Blocked", "Contoso.CustomSource", 4, ""),
            ("Contoso.Manifest", WINGET_SOURCE, 1, ""),
            ("Contoso.Unknown", WINGET_SOURCE, 0, ""),
            ("Contoso.Local", "*PredefinedInstalledSource", 2, "3.0"),
        ],
    )

    pins = {pin.package_id: pin for pin in PinDatabase(path).read()}

    assert pins["Contoso.Pinned"] == Pin("Contoso.Pinned", PinKind.PINNING, "winget")
    assert pins["Contoso.Gated"] == Pin("Contoso.Gated", PinKind.GATING, "msstore", "1.2.*")
    assert pins["Contoso.Blocked"].source == "Contoso.CustomSource"
    assert pins["Contoso.Blocked"].kind is PinKind.BLOCKING
    assert pins["Contoso.Manifest"].kind is PinKind.PINNING
    assert "Contoso.Unknown" not in pins
    assert pins["Contoso.Local"].source is None


def test_a_missing_store_means_no_pins(tmp_path: Path) -> None:
    assert PinDatabase(tmp_path / "absent.db").read() == []


def test_an_unknown_store_layout_is_refused(tmp_path: Path) -> None:
    path = pin_store(tmp_path / "pinning.db", [], major="2")

    with pytest.raises(PinError, match="layout Wingbay does not know"):
        PinDatabase(path).read()


def test_a_broken_store_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "pinning.db"
    path.write_bytes(b"not a database")

    with pytest.raises(PinError, match="Cannot read"):
        PinDatabase(path).read()


def test_the_default_store_is_in_app_installer_local_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    assert PinDatabase.default_path() == (
        tmp_path / "Packages" / "Microsoft.DesktopAppInstaller_8wekyb3d8bbwe" / "LocalState"
        / "pinning.db"
    )  # fmt: skip


def pins_in(path: Path) -> WingetPins:
    return WingetPins(PinDatabase(path), [sys.executable, fake_winget.__file__])


def fake_pins(tmp_path: Path) -> WingetPins:
    return pins_in(tmp_path / "none.db")


def test_winget_pins_add_and_remove(tmp_path: Path) -> None:
    store = fake_pins(tmp_path)

    added = store.add(package("Contoso.Widget"), PinKind.GATING, "1.*")
    removed = store.remove(Pin("Contoso.Widget", PinKind.GATING, "winget", "1.*"))

    assert added.ok, added.message
    assert added.message == "Pin added successfully"
    assert removed.ok
    assert removed.message == "Pin removed successfully"


@pytest.mark.parametrize(
    ("row", "kind", "version", "ok"),
    [
        ((2, ""), PinKind.PINNING, None, True),
        ((3, "1.*"), PinKind.GATING, "1.*", True),
        ((3, "2.*"), PinKind.GATING, "1.*", False),
        ((2, ""), PinKind.BLOCKING, None, False),
        (None, PinKind.PINNING, None, False),
    ],
)
def test_an_added_pin_must_be_in_the_store(
    tmp_path: Path, row: tuple[int, str] | None, kind: PinKind, version: str | None, *, ok: bool
) -> None:
    rows = [("contoso.widget", "Contoso.CustomSource", *row)] if row is not None else []
    path = pin_store(tmp_path / "pinning.db", [*rows, ("Contoso.Other", WINGET_SOURCE, 4, "")])

    outcome = pins_in(path).add(package("Contoso.Widget"), kind, version)

    assert outcome.ok is ok
    assert ok or outcome.message == NOT_ADDED


@pytest.mark.parametrize(
    ("left", "ok"), [(WINGET_SOURCE, False), ("StoreEdgeFD", True), (None, True)]
)
def test_a_removed_pin_must_be_gone_from_the_store(
    tmp_path: Path, left: str | None, *, ok: bool
) -> None:
    rows = [("Contoso.Widget", left, 2, "")] if left is not None else []

    outcome = pins_in(pin_store(tmp_path / "pinning.db", rows)).remove(
        Pin("Contoso.Widget", PinKind.PINNING, "winget")
    )

    assert outcome.ok is ok
    assert ok or outcome.message == NOT_REMOVED


def test_wingets_word_stands_when_the_store_cannot_be_read(tmp_path: Path) -> None:
    path = pin_store(tmp_path / "pinning.db", [], major="2")

    assert pins_in(path).add(package("Contoso.Widget"), PinKind.PINNING, None).ok


def test_winget_pins_reports_the_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_WINGET_MODE", "fail")

    outcome = fake_pins(tmp_path).add(package("Contoso.Widget"), PinKind.PINNING, None)

    assert not outcome.ok
    assert outcome.message == "No installed package found matching input criteria."


def test_winget_pins_without_winget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)

    outcome = WingetPins(PinDatabase(tmp_path / "none.db")).add(package(), PinKind.PINNING, None)

    assert not outcome.ok
    assert "not found" in outcome.message


def test_winget_pins_that_cannot_start(tmp_path: Path) -> None:
    store = WingetPins(PinDatabase(tmp_path / "none.db"), [str(tmp_path / "missing.exe")])

    outcome = store.remove(Pin("Contoso.Widget", PinKind.PINNING, "winget"))

    assert not outcome.ok
    assert outcome.message.startswith("winget pin failed")


def service(world: FakeWorld, pins: FakePins | None) -> PackageService:
    return PackageService(FakeCatalog(world), FakeRunner(world), pin_store=pins)


def test_service_pins_validates_every_request_before_running_any() -> None:
    world = FakeWorld.generate(20)
    pins = FakePins(world)
    first, second = list(world.installed.values())[:2]

    with pytest.raises(PinError):
        service(world, pins).pin(
            [first.package, package("--bad", source="winget")], PinKind.PINNING
        )
    assert first.package.id not in {pin.package_id for pin in pins.pins()}

    outcomes = service(world, pins).pin([first.package, second.package], PinKind.BLOCKING)
    assert all(o.ok for o in outcomes)
    assert world.installed[first.package.id].package.pinned


def test_service_lists_pins_sorted_and_unpins() -> None:
    world = FakeWorld.generate(40)
    pins = FakePins(world)
    listed = service(world, pins).pins()

    assert listed == sorted(listed, key=lambda pin: pin.package_id.casefold())
    assert listed, "the fake world has pinned packages"
    outcomes = service(world, pins).unpin(listed)
    assert all(o.ok for o in outcomes)
    assert pins.pins() == []
    assert not any(e.package.pinned for e in world.installed.values())


def test_service_without_a_pin_store_says_so() -> None:
    world = FakeWorld.generate(5)

    with pytest.raises(PinError, match="not available"):
        service(world, None).pins()


def test_fake_pins_failures() -> None:
    world = FakeWorld.generate(40)
    pins = FakePins(world)
    broken = next(e.package for e in world.installed.values() if "Broken" in e.package.id)

    added = pins.add(broken, PinKind.PINNING, None)
    removed = pins.remove(Pin("Contoso.Nothing", PinKind.PINNING))

    assert not added.ok
    assert not removed.ok
    pins.fail_read = True
    with pytest.raises(PinError):
        pins.pins()
