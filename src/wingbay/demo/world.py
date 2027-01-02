"""In-memory backend with synthetic packages, for ``wingbay --demo`` and tests.

Every package and publisher name here is fictitious.
"""

from __future__ import annotations

import random
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final

from wingbay.history import HistoryEntry
from wingbay.packages import (
    Action,
    CatalogEntry,
    CatalogError,
    ElevationRequirement,
    InstallerFacts,
    InstallerScope,
    InstallerType,
    Package,
    PackageDetails,
    ReleaseNotes,
)
from wingbay.pins import Pin, PinError, PinKind, PinOutcome
from wingbay.planning import PlanItem
from wingbay.risks import RiskySetting
from wingbay.runs import (
    BrokerError,
    BrokerLostError,
    BrokerState,
    CancelToken,
    ItemResult,
    ItemStatus,
    Progress,
    ProgressSink,
)

PUBLISHERS: Final = (
    "Contoso",
    "Fabrikam",
    "Northwind",
    "Tailspin",
    "Woodgrove",
    "Litware",
)
PRODUCTS: Final = (
    "Atlas", "Beacon", "Cinder", "Drift", "Ember", "Flux", "Glyph", "Harbor",
    "Ion", "Juniper", "Kestrel", "Lumen", "Meridian", "Nimbus", "Orbit", "Prism",
    "Quill", "Relay", "Sable", "Tundra", "Umbra", "Vector", "Willow", "Zephyr",
)  # fmt: skip
SUFFIXES: Final = ("", "CLI", "Studio", "Sync", "Viewer", "Toolkit", "Agent", "Desktop")
FAILING_MARKER: Final = "Broken"
REBOOT_MARKER: Final = "Restart"
# The network source; search_remote answers for it, search for the rest.
REMOTE_SOURCE: Final = "msstore"
DEFAULT_SEED: Final = 7


@dataclass(frozen=True, slots=True)
class FakeEntry:
    """One synthetic package with its installer facts."""

    package: Package
    facts: InstallerFacts


@dataclass(slots=True)
class FakeWorld:
    """Synthetic installed and catalog packages."""

    installed: dict[str, FakeEntry] = field(default_factory=dict)
    catalog: dict[str, FakeEntry] = field(default_factory=dict)
    # Ids WinGet keeps a pin for although nothing installs them: stale pins.
    stale_pins: list[str] = field(default_factory=list[str])
    # Every installed version of the packages that have several, newest first.
    side_by_side: dict[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])

    @classmethod
    def generate(cls, count: int = 60, *, seed: int = DEFAULT_SEED) -> FakeWorld:
        """Build ``count`` installed packages and a catalog that covers them.

        About a third have upgrades; a few are pinned, local-only, have an
        unknown version, fail when run, or need a restart.
        """
        rng = random.Random(seed)  # noqa: S311 - demo data, not security
        world = cls()
        names = [
            (publisher, product, suffix)
            for publisher in PUBLISHERS
            for product in PRODUCTS
            for suffix in SUFFIXES
        ]
        rng.shuffle(names)
        for index, (publisher, product, suffix) in enumerate(names[: count * 2]):
            package_id = f"{publisher}.{product}{suffix}"
            name = f"{publisher} {product} {suffix}".strip()
            facts = cls._facts(rng)
            installed = index < count
            current = f"{rng.randint(1, 9)}.{rng.randint(0, 20)}.{rng.randint(0, 99)}"
            newer = cls._bump(current, rng) if rng.random() < 0.35 else None  # noqa: PLR2004 - an arbitrary share of the synthetic packages
            if index % 17 == 3:  # noqa: PLR2004 - sprinkle special cases
                package_id, name = (
                    f"{package_id}{FAILING_MARKER}",
                    f"{name} ({FAILING_MARKER})",
                )
                newer = cls._bump(current, rng)
            if index % 23 == 5:  # noqa: PLR2004 - an arbitrary share of the synthetic packages
                package_id, name = (
                    f"{package_id}{REBOOT_MARKER}",
                    f"{name} ({REBOOT_MARKER})",
                )
                newer = cls._bump(current, rng)
            if index % 31 == 9:  # noqa: PLR2004 - pinned packages fall behind
                newer = cls._bump(current, rng)
            source: str | None = REMOTE_SOURCE if index % 13 == 0 else "winget"
            if installed and index % 19 == 7:  # noqa: PLR2004 - an arbitrary share of the synthetic packages
                source = None
            catalog_package = Package(package_id, name, None, newer or current, source)
            if source is not None:
                world.catalog[package_id] = FakeEntry(catalog_package, facts)
            if installed:
                version = "Unknown" if index % 29 == 11 else current  # noqa: PLR2004 - an arbitrary share of the synthetic packages
                package = Package(
                    package_id,
                    name,
                    version,
                    newer if source is not None else None,
                    source,
                    pinned=index % 31 == 9,  # noqa: PLR2004 - an arbitrary share of the synthetic packages
                )
                world.installed[package_id] = FakeEntry(package, facts)
        stale = next(
            (
                i
                for i, e in world.catalog.items()
                if i not in world.installed and e.package.source == "winget"
            ),
            None,
        )
        world.stale_pins = [] if stale is None else [stale]
        return world

    @staticmethod
    def _bump(version: str, rng: random.Random) -> str:
        """Return a version newer than ``version``."""
        major, minor, patch = (int(part) for part in version.split("."))
        if rng.random() < 0.2:  # noqa: PLR2004 - an arbitrary share of the synthetic packages
            return f"{major + 1}.0.0"
        return f"{major}.{minor}.{patch + rng.randint(1, 9)}"

    def add_side_by_side(self) -> str:
        """Install older versions beside one package's version; return the package's id."""
        package_id, version = next(
            (key, entry.package.installed_version)
            for key, entry in self.installed.items()
            if entry.package.source == "winget"
            and entry.package.installed_version not in {None, "Unknown"}
            and not key.endswith((FAILING_MARKER, REBOOT_MARKER))
        )
        self.side_by_side[package_id] = (version or "", "0.9.1", "0.8.0")
        return package_id

    @staticmethod
    def _facts(rng: random.Random) -> InstallerFacts:
        """Pick plausible installer facts."""
        installer = rng.choice(
            [
                InstallerType.MSI, InstallerType.WIX, InstallerType.INNO,
                InstallerType.EXE,
                InstallerType.NULLSOFT, InstallerType.MSIX, InstallerType.BURN,
                InstallerType.PORTABLE, InstallerType.ZIP,
            ]
        )  # fmt: skip
        elevation = rng.choice(
            [
                ElevationRequirement.UNKNOWN, ElevationRequirement.UNKNOWN,
                ElevationRequirement.ELEVATES_SELF,
                ElevationRequirement.ELEVATION_REQUIRED,
                ElevationRequirement.ELEVATION_PROHIBITED,
            ]
        )  # fmt: skip
        scope = rng.choice([InstallerScope.UNKNOWN, InstallerScope.USER, InstallerScope.SYSTEM])
        nested = InstallerType.PORTABLE if installer is InstallerType.ZIP else InstallerType.UNKNOWN
        return InstallerFacts(
            elevation=elevation,
            scope=scope,
            installer_type=installer,
            nested_type=nested,
            installed_scope=scope,
            installed_type=installer,
            source="winget",
        )


class FakeCatalog:
    """PackageCatalog over a FakeWorld, with an optional simulated delay."""

    def __init__(self, world: FakeWorld, *, delay: float = 0.0, versions: bool = True) -> None:
        self._world = world
        self._delay = delay
        self.fail_next: str | None = None
        # False makes search return rows without versions, as the real bridge
        # does; versions() then fills them in.
        self.with_versions = versions

    def installed(self) -> list[Package]:
        """Return the installed packages; like WinGet, pinned ones show no update."""
        self._pause("list")
        return [self._as_winget(entry.package) for entry in self._world.installed.values()]

    @staticmethod
    def _as_winget(package: Package) -> Package:
        """Hide a pinned package's update the way WinGet's IsUpdateAvailable does."""
        if not package.pinned or package.available_version is None:
            return package
        return replace(
            package,
            pinned=False,
            available_version=None,
            newer_version=package.available_version,
        )

    def search(self, query: str) -> list[Package]:
        """Return local-source packages whose id or name contains ``query``."""
        self._pause("search")
        return [p for p in self._matches(query) if p.source != REMOTE_SOURCE]

    def search_remote(self, query: str) -> list[Package]:
        """Return msstore packages whose id or name contains ``query``."""
        self._pause("search")
        return [p for p in self._matches(query) if p.source == REMOTE_SOURCE]

    def _matches(self, query: str) -> list[Package]:
        text = query.strip().lower()
        if not text:
            return []
        found = [
            entry.package
            for entry in self._world.catalog.values()
            if text in entry.package.id.lower() or text in entry.package.name.lower()
        ]
        if self.with_versions:
            return found
        return [replace(p, available_version=None) for p in found]

    def versions(self, packages: Sequence[Package]) -> dict[str, str]:
        """Return the catalog version of each package the catalog knows."""
        self._pause("versions")
        found = {p.id: self._world.catalog.get(p.id) for p in packages}
        return {
            package_id: entry.package.available_version
            for package_id, entry in found.items()
            if entry is not None and entry.package.available_version is not None
        }

    def installed_versions(self, package_id: str) -> tuple[str, ...]:
        """Return the installed version of one package, if any."""
        self._pause("installed")
        entry = self._world.installed.get(package_id)
        version = entry.package.installed_version if entry is not None else None
        return (version,) if version is not None else ()

    def details(self, package: Package) -> PackageDetails:
        """Return synthetic details; packages outside the catalog have none."""
        self._pause("details")
        entry = self._world.catalog.get(package.id)
        if entry is None:
            return PackageDetails()
        publisher = package.id.split(".", 1)[0]
        return PackageDetails(
            description=f"{entry.package.name} is a synthetic demo package.",
            publisher=publisher,
            homepage=f"https://example.com/{package.id.lower()}",
            license="MIT",
            license_url=f"https://example.com/{package.id.lower()}/license",
        )

    def releases(self, package: Package) -> tuple[str, ...]:
        """Return the catalog version of the package, if the catalog knows it."""
        self._pause("releases")
        entry = self._world.catalog.get(package.id)
        version = entry.package.available_version if entry is not None else None
        return (version,) if version is not None else ()

    def release_notes(self, package: Package, version: str | None) -> ReleaseNotes:
        """Return synthetic release notes."""
        self._pause("release_notes")
        entry = self._world.catalog.get(package.id)
        if entry is None:
            return ReleaseNotes(version)
        version = version or entry.package.available_version
        return ReleaseNotes(
            version,
            f"Fixed a crash when {entry.package.name} starts.\nFixed a memory leak.",
            f"https://example.com/{package.id.lower()}/releases/{version}",
        )

    def facts(self, action: Action, packages: Sequence[Package]) -> dict[str, InstallerFacts]:
        """Return the stored facts for each known package."""
        self._pause("facts")
        table = self._world.catalog if action is Action.INSTALL else self._world.installed
        return {p.id: table[p.id].facts for p in packages if p.id in table}

    def _pause(self, op: str) -> None:
        """Simulate latency and injected failures."""
        if self.fail_next == op:
            self.fail_next = None
            msg = f"Simulated {op} failure"
            raise CatalogError(msg)
        if self._delay:
            time.sleep(self._delay)


class FakeInstalled:
    """InstalledState over a FakeWorld."""

    def __init__(self, world: FakeWorld) -> None:
        self._world = world

    def is_installed(self, package_id: str) -> bool | None:
        """Whether the world has the package."""
        return package_id in self._world.installed

    def versions(
        self,
        package_id: str,
        scope: InstallerScope,  # noqa: ARG002 - protocol signature
    ) -> tuple[str, ...] | None:
        """Every installed version of the package."""
        entry = self._world.installed.get(package_id)
        if entry is None:
            return ()
        several = self._world.side_by_side.get(package_id)
        return several or (entry.package.installed_version or "Unknown",)


class FakeRunner:
    """PackageRunner that changes the FakeWorld instead of the machine."""

    def __init__(self, world: FakeWorld, *, delay: float = 0.0) -> None:
        self._world = world
        self._delay = delay
        self.ran: list[int] = []

    def run(
        self,
        item: PlanItem,
        progress: ProgressSink,
        installer_log: str | None = None,
        cancel: CancelToken | None = None,
    ) -> ItemResult:
        """Pretend to run ``item``, with output lines and a WinGet-style log."""
        self.ran.append(item.seq)
        progress(Progress(item.seq, ItemStatus.RUNNING, "Downloading"))
        progress(Progress(item.seq, ItemStatus.RUNNING, output=f"Found {item.package.id} [demo]"))
        if self._delay:
            time.sleep(self._delay / 2)
        progress(Progress(item.seq, ItemStatus.RUNNING, "Installer running"))
        progress(Progress(item.seq, ItemStatus.RUNNING, output="Starting package install..."))
        if self._delay:
            time.sleep(self._delay / 2)
        if cancel is not None and cancel.is_interrupted:
            return ItemResult(item.seq, ItemStatus.FAILED, message="interrupted")
        result = FakeOutcome.apply(self._world, item)
        if installer_log is None:
            return result
        # The demo has no WinGet, so its log sits where the installer's would.
        winget_log = str(Path(installer_log).with_suffix("").with_suffix(".winget.log"))
        try:
            Path(winget_log).write_text(
                f"[demo] {item.action} {item.package.id}: {result.status}\n", encoding="utf-8"
            )
        except OSError:
            return result
        return replace(result, winget_log=winget_log)


class FakeOutcome:
    """Shared result logic for the fake runner and fake broker."""

    @staticmethod
    def apply(world: FakeWorld, item: PlanItem) -> ItemResult:
        """Change ``world`` as ``item`` would and return the result."""
        package_id = item.package.id
        if FAILING_MARKER in package_id:
            return ItemResult(
                item.seq,
                ItemStatus.FAILED,
                exit_code=1603,
                message="installer exit 1603",
            )
        reboot = REBOOT_MARKER in package_id
        code = 3010 if reboot else 0
        if item.action is Action.UNINSTALL:
            left = [v for v in world.side_by_side.pop(package_id, ()) if v != item.target_version]
            entry = world.installed.pop(package_id, None)
            if left and entry is not None:
                package = replace(entry.package, installed_version=left[0])
                world.installed[package_id] = replace(entry, package=package)
                world.side_by_side[package_id] = tuple(left)
        else:
            entry = world.installed.get(package_id) or world.catalog.get(package_id)
            if entry is not None:
                version = item.target_version or entry.package.available_version
                package = Package(
                    package_id, entry.package.name, version, None, entry.package.source
                )
                world.installed[package_id] = FakeEntry(package, entry.facts)
        return ItemResult(item.seq, ItemStatus.SUCCEEDED, exit_code=code, reboot_required=reboot)


class FakeBrokerSession:
    """BrokerSession that runs admin items in the FakeWorld."""

    def __init__(
        self, world: FakeWorld, items: Sequence[PlanItem], lose_before: set[int] | None = None
    ) -> None:
        self._world = world
        self._items = {item.seq: item for item in items if item.package.source == "winget"}
        self._done: set[int] = set()
        self.closed = False
        # Seqs before which the broker stops, once each, as if it had exited.
        self._lose_before = lose_before if lose_before is not None else set()

    def accepts(self, seq: int) -> bool:
        """True for frozen seqs that have not run."""
        return seq in self._items and seq not in self._done and not self.closed

    def run(
        self,
        seq: int,
        progress: ProgressSink,
        cancel: CancelToken | None = None,  # noqa: ARG002 - fake items finish at once
    ) -> ItemResult:
        """Pretend to run the frozen item ``seq`` elevated."""
        if not self.accepts(seq):
            msg = f"Seq {seq} is not in the broker's frozen plan"
            raise BrokerError(msg)
        if seq in self._lose_before:
            self._lose_before.discard(seq)
            self.closed = True
            msg = "Broker error: idle timeout"
            raise BrokerLostError(msg, started=False)
        self._done.add(seq)
        progress(Progress(seq, ItemStatus.RUNNING, "Running as administrator"))
        return FakeOutcome.apply(self._world, self._items[seq])

    def close(self) -> None:
        """Mark the session closed."""
        self.closed = True


class FakeBrokerGateway:
    """BrokerGateway for demos and tests; counts simulated UAC prompts."""

    def __init__(self, world: FakeWorld, state: BrokerState = BrokerState.READY) -> None:
        self._world = world
        self._state = state
        self.prompts = 0
        self.fail_open = False
        # Seqs before which an open broker stops once (ADR-0021).
        self.lose_before: set[int] = set()

    def state(self) -> BrokerState:
        """Return the configured state."""
        return self._state

    def can_run(self, item: PlanItem) -> bool:
        """Only winget-source items run in the fake broker."""
        return item.package.source == "winget"

    def open(self, items: Sequence[PlanItem]) -> FakeBrokerSession:
        """Simulate one UAC prompt and freeze the eligible items."""
        if self.fail_open:
            msg = "The UAC prompt was declined"
            raise BrokerError(msg)
        session = FakeBrokerSession(self._world, items, self.lose_before)
        if any(session.accepts(item.seq) for item in items):
            self.prompts += 1
        return session


class FakePins:
    """PinStore over a FakeWorld: pins change the world's installed packages."""

    def __init__(self, world: FakeWorld) -> None:
        self._world = world
        self._pins: dict[str, Pin] = {
            entry.package.id: Pin(entry.package.id, PinKind.PINNING, entry.package.source)
            for entry in world.installed.values()
            if entry.package.pinned
        }
        for package_id in world.stale_pins:
            entry = world.catalog[package_id]
            self._pins[package_id] = Pin(package_id, PinKind.BLOCKING, entry.package.source)
        self.fail_read = False

    def pins(self) -> list[Pin]:
        """Return the pins."""
        if self.fail_read:
            msg = "Simulated pin store failure"
            raise PinError(msg)
        return list(self._pins.values())

    def add(self, package: Package, kind: PinKind, version: str | None) -> PinOutcome:
        """Pin ``package``; ids marked Broken fail."""
        if FAILING_MARKER in package.id:
            return PinOutcome(package.id, ok=False, message="Simulated pin failure")
        self._pins[package.id] = Pin(package.id, kind, package.source, version or "")
        self._mark(package.id, pinned=True)
        return PinOutcome(package.id, ok=True, message=f"Pinned as {kind}")

    def remove(self, pin: Pin) -> PinOutcome:
        """Remove ``pin``."""
        if self._pins.pop(pin.package_id, None) is None:
            return PinOutcome(pin.package_id, ok=False, message="No pin found")
        self._mark(pin.package_id, pinned=False)
        return PinOutcome(pin.package_id, ok=True, message="Pin removed")

    def _mark(self, package_id: str, *, pinned: bool) -> None:
        entry = self._world.installed.get(package_id)
        if entry is not None:
            self._world.installed[package_id] = replace(
                entry, package=replace(entry.package, pinned=pinned)
            )


class FakeSettingsProbe:
    """SettingsProbe for demos and tests: the risky settings it is given."""

    def __init__(self, *risks: RiskySetting) -> None:
        self.risks = risks

    def risky(self) -> tuple[RiskySetting, ...]:
        """Return the configured settings."""
        return self.risks


class MemoryAcknowledgements:
    """Acknowledgements kept in memory; ``fail`` makes saving raise."""

    def __init__(self, *names: str) -> None:
        self.names = set(names)
        self.fail = False

    def acknowledged(self) -> frozenset[str]:
        """Return the accepted names."""
        return frozenset(self.names)

    def acknowledge(self, names: Iterable[str]) -> None:
        """Add ``names``, or raise when ``fail`` is set."""
        if self.fail:
            msg = "read-only"
            raise OSError(msg)
        self.names.update(names)

    def clear(self) -> None:
        """Forget every name, or raise when ``fail`` is set."""
        if self.fail:
            msg = "read-only"
            raise OSError(msg)
        self.names.clear()


class MemoryHistory:
    """HistoryStore kept in memory; ``fail`` makes appending raise."""

    def __init__(self, *entries: HistoryEntry) -> None:
        self.saved = list(entries)
        self.fail = False

    def append(self, entries: list[HistoryEntry]) -> None:
        """Add ``entries``, or raise when ``fail`` is set."""
        if self.fail:
            msg = "read-only"
            raise OSError(msg)
        self.saved.extend(entries)

    def entries(self) -> list[HistoryEntry]:
        """Return every entry, oldest first."""
        return list(self.saved)


class FakeManifests:
    """DependencyReader over fixed manifests; ids it does not know cannot be read."""

    def __init__(self, entries: Sequence[CatalogEntry] = ()) -> None:
        self.entries = {entry.id.casefold(): entry for entry in entries}
        self.reads: list[str] = []

    @classmethod
    def of(cls, world: FakeWorld) -> FakeManifests:
        """A manifest without dependencies for every catalog package, from its own site."""
        return cls(
            [
                CatalogEntry(
                    package_id,
                    entry.package.name,
                    download_site=cls.site(package_id),
                )
                for package_id, entry in world.catalog.items()
            ]
        )

    @staticmethod
    def site(package_id: str) -> str:
        """A synthetic host on the publisher's own site."""
        publisher = package_id.split(".", 1)[0].lower()
        return f"downloads.{publisher}.example"

    def read(
        self, package_id: str, version: str | None = None, source: str | None = None
    ) -> CatalogEntry | None:
        """The fixed entry for ``package_id``, with the asked version and source."""
        self.reads.append(package_id)
        entry = self.entries.get(package_id.casefold())
        if entry is None:
            return None
        return replace(entry, version=version or entry.version, source=source or entry.source)
