"""PackageService: list, search, propose, revise, and run over the fake backend."""

from __future__ import annotations

from collections.abc import Sequence

from tests.support.builders import ProgressLog, package
from wingbay.demo import FakeBrokerGateway, FakeCatalog, FakePins, FakeRunner, FakeWorld
from wingbay.packages import (
    Action,
    CatalogError,
    ElevationRequirement,
    InstallerFacts,
    Package,
    PackageDetails,
    ReleaseNotes,
)
from wingbay.planning import Privilege, Request, Route
from wingbay.planning.models import RouteReason
from wingbay.runs import BrokerState, CancelToken, PackageService


def test_installed_is_sorted_by_name(service: PackageService) -> None:
    names = [p.name.casefold() for p in service.installed()]

    assert names == sorted(names)


def test_search_finds_catalog_packages(service: PackageService) -> None:
    results = service.search("contoso")

    assert results
    assert all("contoso" in (p.id + p.name).casefold() for p in results)


def test_broker_state_without_a_gateway(world: FakeWorld) -> None:
    bare = PackageService(FakeCatalog(world), FakeRunner(world))

    assert bare.broker_state() is BrokerState.NOT_INSTALLED


def test_propose_reports_the_broker_and_prompt_count(service: PackageService) -> None:
    upgradable = [p for p in service.installed() if p.is_upgradable][:5]

    proposal = service.propose([Request(p, Action.UPGRADE) for p in upgradable])

    assert proposal.broker_ready
    brokered = [i for i in proposal.plan.admin_items if i.package.source == "winget"]
    alone = len(proposal.plan.admin_items) - len(brokered)
    assert proposal.expected_prompts == alone + (1 if brokered else 0)
    assert len(proposal.plan) == len(upgradable)


class AdminFactsCatalog:
    """Catalog that reports every package as needing elevation."""

    def installed(self) -> list[Package]:
        return []

    def search(self, query: str) -> list[Package]:  # noqa: ARG002 - protocol signature
        return []

    def search_remote(self, query: str) -> list[Package]:  # noqa: ARG002 - protocol signature
        return []

    def versions(self, packages: Sequence[Package]) -> dict[str, str]:  # noqa: ARG002 - protocol signature
        return {}

    def installed_versions(self, package_id: str) -> tuple[str, ...]:  # noqa: ARG002 - protocol signature
        return ()

    def details(self, package: Package) -> PackageDetails:  # noqa: ARG002 - protocol signature
        return PackageDetails()

    def releases(self, package: Package) -> tuple[str, ...]:  # noqa: ARG002 - protocol signature
        return ()

    def release_notes(self, package: Package, version: str | None) -> ReleaseNotes:  # noqa: ARG002 - protocol signature
        return ReleaseNotes(version)

    def facts(self, action: Action, packages: Sequence[Package]) -> dict[str, InstallerFacts]:  # noqa: ARG002 - protocol signature
        return {p.id: InstallerFacts(ElevationRequirement.ELEVATION_REQUIRED) for p in packages}


def test_admin_items_outside_the_broker_prompt_on_their_own(world: FakeWorld) -> None:
    service = PackageService(AdminFactsCatalog(), FakeRunner(world), FakeBrokerGateway(world))
    store = package("Contoso.StoreApp", source="msstore")
    requests = [
        Request(package("Contoso.A"), Action.UPGRADE),
        Request(package("Contoso.B"), Action.UPGRADE),
        Request(store, Action.UPGRADE),
    ]

    proposal = service.propose(requests)

    assert len(proposal.plan.admin_items) == 3
    assert proposal.expected_prompts == 2
    assert [i.package.id for i in proposal.unbrokered] == ["Contoso.StoreApp"]
    assert proposal.broker_note is not None
    assert "Contoso.StoreApp" in proposal.broker_note


def test_no_broker_note_when_the_broker_takes_everything(world: FakeWorld) -> None:
    service = PackageService(AdminFactsCatalog(), FakeRunner(world), FakeBrokerGateway(world))

    proposal = service.propose([Request(package("Contoso.A"), Action.UPGRADE)])

    assert proposal.expected_prompts == 1
    assert proposal.broker_note is None


def test_without_a_ready_broker_each_admin_item_prompts(world: FakeWorld) -> None:
    gateway = FakeBrokerGateway(world, BrokerState.NOT_INSTALLED)
    service = PackageService(AdminFactsCatalog(), FakeRunner(world), gateway)
    requests = [Request(package(f"Contoso.P{n}"), Action.UPGRADE) for n in range(3)]

    proposal = service.propose(requests)

    assert proposal.expected_prompts == 3
    assert proposal.unbrokered == ()


class BrokenFactsCatalog:
    """Catalog whose facts call fails."""

    def installed(self) -> list[Package]:
        return []

    def search(self, query: str) -> list[Package]:  # noqa: ARG002 - protocol signature
        return []

    def search_remote(self, query: str) -> list[Package]:  # noqa: ARG002 - protocol signature
        return []

    def versions(self, packages: Sequence[Package]) -> dict[str, str]:  # noqa: ARG002 - protocol signature
        return {}

    def installed_versions(self, package_id: str) -> tuple[str, ...]:  # noqa: ARG002 - protocol signature
        return ()

    def details(self, package: Package) -> PackageDetails:  # noqa: ARG002 - protocol signature
        return PackageDetails()

    def releases(self, package: Package) -> tuple[str, ...]:  # noqa: ARG002 - protocol signature
        return ()

    def release_notes(self, package: Package, version: str | None) -> ReleaseNotes:  # noqa: ARG002 - protocol signature
        return ReleaseNotes(version)

    def facts(self, action: Action, packages: Sequence[Package]) -> dict[str, InstallerFacts]:  # noqa: ARG002 - protocol signature
        msg = "bridge exited"
        raise CatalogError(msg)


def test_missing_facts_become_a_warning_not_a_failure(world: FakeWorld) -> None:
    service = PackageService(BrokenFactsCatalog(), FakeRunner(world))

    proposal = service.propose([Request(package(), Action.UPGRADE)])

    assert proposal.plan.items[0].decision.reason is RouteReason.UNKNOWN_DEFAULT
    assert "bridge exited" in proposal.warnings[0]


def test_revise_reuses_facts_and_applies_overrides(service: PackageService) -> None:
    admin = next(
        p
        for p in service.installed()
        if p.is_upgradable
        and service.propose([Request(p, Action.UPGRADE)]).plan.items[0].decision.is_admin
    )
    proposal = service.propose([Request(admin, Action.UPGRADE)])

    revised = service.revise(proposal, {admin.id: Route.USER})

    assert revised.plan.items[0].decision.reason is RouteReason.DEMOTED
    assert revised.facts is proposal.facts
    assert revised.overrides == {admin.id: Route.USER}


def test_run_uses_one_broker_prompt(
    service: PackageService, gateway: FakeBrokerGateway, progress: ProgressLog
) -> None:
    upgradable = [p for p in service.installed() if p.is_upgradable]
    proposal = service.propose([Request(p, Action.UPGRADE) for p in upgradable])

    summary = service.run(proposal.plan, progress, CancelToken())

    assert len(summary.results) == len(upgradable)
    assert gateway.prompts == (1 if proposal.plan.admin_items else 0)


def test_privileges_summarize_each_route() -> None:
    world = FakeWorld.generate(40)
    service = PackageService(FakeCatalog(world), FakeRunner(world), FakeBrokerGateway(world))
    packages = [e.package for e in world.installed.values() if e.package.is_upgradable]

    found = service.privileges(Action.UPGRADE, packages)

    assert set(found) == {p.id for p in packages}
    assert {Privilege.ADMIN, Privilege.USER} <= set(found.values())


def test_privileges_are_empty_when_facts_fail() -> None:
    world = FakeWorld.generate(40)
    catalog = FakeCatalog(world)
    catalog.fail_next = "facts"
    service = PackageService(catalog, FakeRunner(world), FakeBrokerGateway(world))

    assert service.privileges(Action.UPGRADE, [next(iter(world.installed.values())).package]) == {}


def test_installed_shows_updates_winget_hides_for_pins() -> None:
    world = FakeWorld.generate(40)
    pinned = next(e.package for e in world.installed.values() if e.package.pinned)
    service = PackageService(FakeCatalog(world), FakeRunner(world), pin_store=FakePins(world))

    listed = next(p for p in service.installed() if p.id == pinned.id)

    assert listed.pinned
    assert listed.available_version == pinned.available_version


def test_installed_without_readable_pins_keeps_catalog_view() -> None:
    world = FakeWorld.generate(40)
    pins = FakePins(world)
    pins.fail_read = True
    service = PackageService(FakeCatalog(world), FakeRunner(world), pin_store=pins)

    assert not any(p.pinned for p in service.installed())
