"""Remember slow WinGet reads for a while, so Review can reuse what was read ahead (ADR-0044)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Hashable, Sequence
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any, Final, cast

from wingbay.packages import (
    Action,
    CatalogEntry,
    DependencyReader,
    InstallerFacts,
    Package,
    PackageCatalog,
)
from wingbay.runs.core.errors import ReadsStoppedError

# How long a read counts as current. Programs outside Wingbay can change what it says.
READ_SECONDS: Final = 60.0


@dataclass(frozen=True, slots=True)
class Read:
    """One read: when it started, and its result once it has one."""

    started: float
    result: Future[Any]


class RecentReads:
    """Share each read between threads, and keep its result for :data:`READ_SECONDS`.

    A thread that asks for a read another thread has started waits for that one
    instead of starting its own. Failed reads are not kept.
    """

    def __init__(
        self, seconds: float = READ_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._seconds = seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._reads: dict[Hashable, Read] = {}
        self._stopped = False

    def get[T](
        self, key: Hashable, read: Callable[[], T], *, keep: Callable[[T], bool] = lambda _: True
    ) -> T:
        """The current result for ``key``, from ``read`` unless it is known or on its way.

        ``keep`` says whether a result may be reused; one it refuses only goes to
        the threads already waiting for it.

        Raises:
            ReadsStoppedError: If :meth:`stop` was called.
        """
        with self._lock:
            if self._stopped:
                msg = "Wingbay is closing"
                raise ReadsStoppedError(msg)
            known = self._reads.get(key)
            if known is not None and self._current(known):
                mine = None
            else:
                mine = known = Read(self._clock(), Future())
                self._reads[key] = mine
        if mine is None:
            return cast("T", known.result.result())
        try:
            value = read()
        except BaseException as err:
            self._forget(key, mine)
            mine.result.set_exception(err)
            raise
        if not keep(value):
            self._forget(key, mine)
        mine.result.set_result(value)
        return value

    def clear(self) -> None:
        """Forget every read; one still on its way only reaches the threads waiting for it."""
        with self._lock:
            self._reads = {}

    def stop(self) -> None:
        """Start no more reads, so closing the app waits only for those on their way."""
        with self._lock:
            self._stopped = True

    def _current(self, known: Read) -> bool:
        """Whether ``known`` is on its way, or recent enough to use."""
        return not known.result.done() or self._clock() - known.started < self._seconds

    def _forget(self, key: Hashable, mine: Read) -> None:
        """Drop ``mine``, unless another read took its place."""
        with self._lock:
            if self._reads.get(key) is mine:
                del self._reads[key]


class RecentManifests:
    """DependencyReader that shares and remembers manifests; an unreadable one is not kept."""

    def __init__(self, reader: DependencyReader, reads: RecentReads) -> None:
        self._reader = reader
        self._reads = reads

    def read(
        self, package_id: str, version: str | None = None, source: str | None = None
    ) -> CatalogEntry | None:
        """What the catalog says about one version, or None when it cannot be read."""
        key = ("manifest", package_id.casefold(), version, source)
        try:
            return self._reads.get(
                key,
                lambda: self._reader.read(package_id, version, source),
                keep=lambda entry: entry is not None,
            )
        except ReadsStoppedError:
            return None


class KnownFacts:
    """Elevation facts already read for the current package list.

    The catalog answers from its last list, so facts stay right until the next
    one. The Admin column reads most of them before Review needs them.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._facts: dict[tuple[Action, str], InstallerFacts] = {}

    def read(
        self, catalog: PackageCatalog, action: Action, packages: Sequence[Package]
    ) -> dict[str, InstallerFacts]:
        """Facts by package id, asking ``catalog`` only for the ones not known yet.

        Raises:
            CatalogError: If the catalog cannot be read.
        """
        found, missing = self._split(self._facts, action, packages)
        if not missing:
            return found
        with self._lock:
            # Another thread may have read them meanwhile. A clear() during the
            # read swaps the dict, so facts of the old list never join the new one.
            facts = self._facts
            found, missing = self._split(facts, action, packages)
            if missing:
                fresh = catalog.facts(action, missing)
                facts.update({(action, package_id): f for package_id, f in fresh.items()})
                found.update(fresh)
        return found

    def clear(self) -> None:
        """Forget every fact: there is a new package list."""
        self._facts = {}

    @staticmethod
    def _split(
        facts: dict[tuple[Action, str], InstallerFacts], action: Action, packages: Sequence[Package]
    ) -> tuple[dict[str, InstallerFacts], list[Package]]:
        """The known facts by package id, and the packages without any."""
        known = {p.id: facts.get((action, p.id)) for p in packages}
        found = {package_id: f for package_id, f in known.items() if f is not None}
        return found, [p for p in packages if p.id not in found]
