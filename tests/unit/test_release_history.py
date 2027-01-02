"""Release notes: which versions an upgrade moves through, and reading their notes."""

from __future__ import annotations

from dataclasses import replace
from typing import override

import pytest

from tests.support.builders import package
from wingbay.demo import FakeCatalog, FakeRunner, FakeWorld
from wingbay.packages import Package, ReleaseHistory, ReleaseNotes
from wingbay.runs import PackageService


class ReleasesCatalog(FakeCatalog):
    """A catalog that offers fixed versions and records which notes were read."""

    def __init__(self, *offered: str) -> None:
        super().__init__(FakeWorld())
        self.offered = offered
        self.read: list[str | None] = []

    @override
    def releases(self, package: Package) -> tuple[str, ...]:
        return self.offered

    @override
    def release_notes(self, package: Package, version: str | None) -> ReleaseNotes:
        self.read.append(version)
        return ReleaseNotes(version, f"Changes in {version}.")


def histories(catalog: FakeCatalog, asked: Package) -> list[ReleaseHistory]:
    return list(PackageService(catalog, FakeRunner(FakeWorld())).release_history(asked))


def test_an_upgrade_covers_every_version_it_passes_newest_first() -> None:
    asked = package(installed="1.9", available="1.12")

    between = ReleaseHistory.between(asked, ["1.10", "1.9", "1.12", "1.11", "1.8", "2.0"])

    assert between == ("1.12", "1.11", "1.10")


def test_the_target_is_listed_even_when_the_sources_leave_it_out() -> None:
    asked = package(installed="1.0", available="2.0")

    assert ReleaseHistory.between(asked, []) == ("2.0",)


def test_a_version_spelled_two_ways_is_listed_once() -> None:
    asked = package(installed="1.0", available="2.0")

    assert ReleaseHistory.between(asked, ["1.5", "1.5.0", "2.0.0"]) == ("2.0", "1.5.0")


def test_notes_arrive_one_version_at_a_time() -> None:
    catalog = ReleasesCatalog("1.1", "1.2")

    found = histories(catalog, package(installed="1.0", available="1.2"))

    assert [[r.version for r in h.releases] for h in found] == [["1.2"], ["1.2", "1.1"]]


def test_a_long_way_behind_reads_the_newest_versions_and_counts_the_rest() -> None:
    catalog = ReleasesCatalog(*(f"1.{n}" for n in range(1, 14)))

    last = histories(catalog, package(installed="1.0", available="1.13"))[-1]

    assert len(catalog.read) == ReleaseHistory.LIMIT
    assert last.releases[0].version == "1.13"
    assert last.older == 3


@pytest.mark.parametrize(
    ("asked", "version"),
    [
        (package(installed="1.0", available=None), "1.0"),
        (package(installed="Unknown", available="2.0"), "2.0"),
        (package(installed=None, available="2.0"), "2.0"),
        (package(installed=None, available=None), None),
    ],
    ids=["up to date", "unknown version", "not installed", "version still loading"],
)
def test_only_one_version_is_read_without_a_known_range(
    asked: Package, version: str | None
) -> None:
    catalog = ReleasesCatalog("1.0", "1.5", "2.0")

    histories(catalog, asked)

    assert catalog.read == [version]


def test_a_pinned_package_shows_the_update_its_pin_hides() -> None:
    asked = replace(package(installed="1.0", available=None), newer_version="1.1")

    assert ReleaseHistory.target(asked) == "1.1"
