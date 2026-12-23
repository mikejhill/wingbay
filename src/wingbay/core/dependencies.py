"""Find the dependencies a plan must install first (ADR-0022)."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Final

from wingbay.core.planner import Request
from wingbay.core.ports import DependencyReader
from wingbay.models import Action, CatalogEntry, Dependency, Package, WinGetVersion

logger = logging.getLogger(__name__)

# Dependencies of dependencies, this deep at most; deeper ones count as unknown.
MAX_DEPTH: Final = 4
READERS: Final = 4
DEFAULT_SOURCE: Final = "winget"


@dataclass(frozen=True, slots=True)
class Resolution:
    """The dependency steps a plan adds, and what each step needs."""

    # Installs to add, one per missing dependency.
    extra: tuple[Request, ...] = ()
    # Package id to the ids of the steps it needs, by casefolded id.
    needs: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    # How far below a selected package each dependency step sits (1 = direct).
    depth: Mapping[str, int] = field(default_factory=dict[str, int])
    # Packages whose dependencies could not be read or planned.
    unknown: frozenset[str] = frozenset()
    # Packages that also need Windows features or other things WinGBay cannot plan.
    others: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    warnings: tuple[str, ...] = ()

    @staticmethod
    def fold(package_id: str) -> str:
        """The key ids are compared by, as WinGet compares them."""
        return package_id.casefold()


class DependencyWalk:
    """What the resolver has found so far."""

    def __init__(self, requests: Sequence[Request]) -> None:
        self.chosen = {Resolution.fold(r.package.id): r for r in requests}
        self.names = {Resolution.fold(r.package.id): r.package.name for r in requests}
        self.needs: dict[str, list[str]] = {}
        self.depth: dict[str, int] = {}
        self.unknown: set[str] = set()
        self.others: dict[str, tuple[str, ...]] = {}
        self.warnings: list[str] = []
        self.extra: dict[str, Request] = {}
        self._seen: set[str] = set()

    def unread(
        self, level: list[tuple[str, str | None, str | None]]
    ) -> list[tuple[str, str | None, str | None]]:
        """The packages of ``level`` not read yet; they count as read from now on."""
        todo = [entry for entry in level if Resolution.fold(entry[0]) not in self._seen]
        self._seen.update(Resolution.fold(entry[0]) for entry in todo)
        return todo

    def removed(self, request: Request | None, parent: str, package_id: str) -> bool:
        """True, with a warning, when this run uninstalls what ``parent`` needs."""
        if request is None or request.action is not Action.UNINSTALL:
            return False
        self.warnings.append(
            f"This run removes {request.package.name}, "
            f"which {self.names.get(parent, package_id)} needs."
        )
        return True

    def add(self, key: str, request: Request) -> None:
        """Plan an install step for a missing dependency."""
        self.extra[key] = request
        self.names[key] = request.package.name

    def link(self, parent: str, key: str) -> None:
        """``parent`` needs the step for ``key`` first."""
        self.needs.setdefault(parent, []).append(key)
        self.depth[key] = max(self.depth.get(key, 0), self.depth.get(parent, 0) + 1)

    def resolution(self) -> Resolution:
        """The finished result."""
        return Resolution(
            tuple(self.extra.values()),
            {k: tuple(dict.fromkeys(v)) for k, v in self.needs.items() if v},
            self.depth,
            frozenset(self.unknown),
            self.others,
            tuple(dict.fromkeys(self.warnings)),
        )


class DependencyResolver:
    """Read manifests, transitively, and turn missing dependencies into install steps."""

    def __init__(self, reader: DependencyReader, installed: Mapping[str, Package]) -> None:
        self._reader = reader
        # Installed packages by casefolded id.
        self._installed = installed

    def resolve(self, requests: Sequence[Request]) -> Resolution:
        """The dependency steps ``requests`` need."""
        walk = DependencyWalk(requests)
        level = [
            (r.package.id, self._version(r), r.package.source)
            for r in requests
            if r.action is not Action.UNINSTALL
        ]
        for distance in range(1, MAX_DEPTH + 2):
            todo = walk.unread(level)
            if not todo:
                break
            level = []
            for (package_id, _version, source), entry in zip(
                todo, self._read_all(todo), strict=True
            ):
                if entry is None or distance > MAX_DEPTH:
                    walk.unknown.add(Resolution.fold(package_id))
                    continue
                level += self._follow(walk, package_id, source, entry)
        return walk.resolution()

    def _follow(
        self, walk: DependencyWalk, package_id: str, source: str | None, entry: CatalogEntry
    ) -> list[tuple[str, str | None, str | None]]:
        """Record what one package needs; the new dependency steps to read next."""
        parent = Resolution.fold(package_id)
        if entry.others:
            walk.others[parent] = entry.others
        nxt: list[tuple[str, str | None, str | None]] = []
        for dependency in entry.dependencies:
            key = Resolution.fold(dependency.id)
            request = walk.chosen.get(key)
            if key == parent or walk.removed(request, parent, package_id):
                continue
            if request is None and key not in walk.extra:
                if self._satisfied(dependency):
                    continue
                found = self._planned(dependency, source)
                if found is None:
                    walk.unknown.add(parent)
                    continue
                walk.add(key, found)
                nxt.append((dependency.id, None, found.package.source))
            walk.link(parent, key)
        return nxt

    # Internals

    @staticmethod
    def _version(request: Request) -> str | None:
        """The version the step will install: the upgrade target, or the latest."""
        return request.package.available_version if request.action is Action.UPGRADE else None

    def _read_all(
        self, todo: list[tuple[str, str | None, str | None]]
    ) -> list[CatalogEntry | None]:
        """Read several manifests at once; each ``winget show`` takes about half a second."""
        if len(todo) == 1:
            return [self._read(*todo[0])]
        with ThreadPoolExecutor(max_workers=READERS) as pool:
            return list(pool.map(lambda entry: self._read(*entry), todo))

    def _read(
        self, package_id: str, version: str | None, source: str | None
    ) -> CatalogEntry | None:
        try:
            return self._reader.read(package_id, version, source or DEFAULT_SOURCE)
        except Exception:  # a reader failure must never block a plan
            logger.exception("Reading the manifest of %s failed", package_id)
            return None

    def _satisfied(self, dependency: Dependency) -> bool:
        """True when it is installed, at the minimum version if the manifest names one."""
        installed = self._installed.get(Resolution.fold(dependency.id))
        if installed is None or installed.installed_version is None:
            return False
        if dependency.minimum is None:
            return True
        return WinGetVersion.at_least(installed.installed_version, dependency.minimum)

    def _planned(self, dependency: Dependency, source: str | None) -> Request | None:
        """An install step for a missing dependency, or None if the catalog cannot give one."""
        entry = self._read(dependency.id, None, source)
        if entry is None or entry.version is None:
            return None
        if dependency.minimum is not None and not WinGetVersion.at_least(
            entry.version, dependency.minimum
        ):
            logger.warning(
                "%s %s is older than the %s needed", entry.id, entry.version, dependency.minimum
            )
            return None
        installed = self._installed.get(Resolution.fold(dependency.id))
        package = Package(
            entry.id,
            entry.name,
            installed_version=installed.installed_version if installed is not None else None,
            available_version=entry.version,
            source=source or DEFAULT_SOURCE,
        )
        return Request(package, Action.INSTALL)
