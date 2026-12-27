"""The demo backend behaves like a small, deterministic WinGet."""

from __future__ import annotations

import pytest

from tests.support.builders import ADMIN, ProgressLog, item, package
from wingbay.backend.fake import (
    FakeBrokerGateway,
    FakeCatalog,
    FakeRunner,
    FakeWorld,
)
from wingbay.exceptions import BrokerError
from wingbay.models import ItemStatus
from wingbay.packages import Action, CatalogError


def test_generation_is_deterministic() -> None:
    first = FakeWorld.generate(30, seed=3)
    second = FakeWorld.generate(30, seed=3)

    assert list(first.installed) == list(second.installed)


def test_world_has_every_special_case() -> None:
    packages = [e.package for e in FakeWorld.generate(300).installed.values()]

    assert len(packages) == 300
    assert any(p.pinned for p in packages)
    assert any(p.has_unknown_version for p in packages)
    assert any(p.is_local_only for p in packages)
    assert any(p.is_upgradable for p in packages)


def test_names_are_fictitious() -> None:
    publishers = {e.package.id.split(".")[0] for e in FakeWorld.generate(300).installed.values()}

    assert publishers <= {"Contoso", "Fabrikam", "Northwind", "Tailspin", "Woodgrove", "Litware"}


def test_catalog_search_and_facts(world: FakeWorld) -> None:
    catalog = FakeCatalog(world)
    found = catalog.search("Contoso")

    facts = catalog.facts(Action.INSTALL, found[:3])

    assert set(facts) == {p.id for p in found[:3]}
    assert catalog.search("   ") == []


def test_catalog_can_simulate_a_failure(world: FakeWorld) -> None:
    catalog = FakeCatalog(world)
    catalog.fail_next = "list"

    with pytest.raises(CatalogError):
        catalog.installed()
    assert catalog.installed(), "only the next call fails"


def test_runner_upgrades_the_world(world: FakeWorld, progress: ProgressLog) -> None:
    target = next(e.package for e in world.installed.values() if e.package.is_upgradable
                  and "Broken" not in e.package.id)  # fmt: skip
    plan_item = item(1, pkg=target, target=target.available_version)

    result = FakeRunner(world).run(plan_item, progress)

    assert result.status is ItemStatus.SUCCEEDED
    assert world.installed[target.id].package.installed_version == target.available_version
    assert not world.installed[target.id].package.is_upgradable


def test_runner_fails_broken_packages(world: FakeWorld, progress: ProgressLog) -> None:
    broken = package("Contoso.ThingBroken")

    result = FakeRunner(world).run(item(1, pkg=broken), progress)

    assert (result.status, result.exit_code) == (ItemStatus.FAILED, 1603)


def test_runner_reports_restarts(world: FakeWorld, progress: ProgressLog) -> None:
    result = FakeRunner(world).run(item(1, pkg=package("Contoso.ThingRestart")), progress)

    assert result.reboot_required


def test_uninstall_removes_the_package(world: FakeWorld, progress: ProgressLog) -> None:
    target = next(iter(world.installed.values())).package

    FakeRunner(world).run(item(1, action=Action.UNINSTALL, pkg=target, target=None), progress)

    assert target.id not in world.installed


def test_broker_counts_one_prompt_and_runs_frozen_items(
    world: FakeWorld, progress: ProgressLog
) -> None:
    gateway = FakeBrokerGateway(world)
    session = gateway.open([item(1, decision=ADMIN), item(2, decision=ADMIN)])

    session.run(1, progress)

    assert gateway.prompts == 1
    assert not session.accepts(1)
    with pytest.raises(BrokerError):
        session.run(1, progress)
    session.close()
    assert not session.accepts(2)


def test_broker_skips_other_sources(world: FakeWorld) -> None:
    gateway = FakeBrokerGateway(world)

    session = gateway.open([item(1, pkg=package(source="msstore"), decision=ADMIN)])

    assert (gateway.prompts, session.accepts(1)) == (0, False)


def test_broker_can_simulate_a_declined_prompt(world: FakeWorld) -> None:
    gateway = FakeBrokerGateway(world)
    gateway.fail_open = True

    with pytest.raises(BrokerError, match="declined"):
        gateway.open([item(1, decision=ADMIN)])
