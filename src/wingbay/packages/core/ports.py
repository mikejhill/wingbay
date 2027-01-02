"""Ports for reading packages: the catalog and package manifests."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from wingbay.packages.core.models import (
    Action,
    CatalogEntry,
    InstallerFacts,
    Package,
    PackageDetails,
    ReleaseNotes,
)


class PackageCatalog(Protocol):
    """Read packages and elevation facts from WinGet."""

    def installed(self) -> list[Package]:
        """Return every installed package, with available upgrades filled in."""

    def search(self, query: str) -> list[Package]:
        """Return packages matching ``query`` from local, pre-indexed sources (winget).

        Must be fast: ``available_version`` may be None, and ``versions`` fills it.
        """

    def search_remote(self, query: str) -> list[Package]:
        """Return packages matching ``query`` from network sources (msstore).

        Slower than ``search``; call it after showing the local results.
        ``available_version`` may be None.
        """

    def versions(self, packages: Sequence[Package]) -> dict[str, str]:
        """Return the version an install would get, keyed by package id.

        Packages the catalog cannot resolve are left out.
        """

    def installed_versions(self, package_id: str) -> tuple[str, ...]:
        """Return the versions of one package installed right now; empty when it is not.

        Raises:
            CatalogError: If the catalog cannot be read.
        """

    def details(self, package: Package) -> PackageDetails:
        """Return what ``package`` is, from its catalog manifest.

        Raises:
            CatalogError: If the catalog cannot be read.
        """

    def releases(self, package: Package) -> tuple[str, ...]:
        """Return every version of ``package`` the sources offer, in any order.

        Raises:
            CatalogError: If the catalog cannot be read.
        """

    def release_notes(self, package: Package, version: str | None) -> ReleaseNotes:
        """Return what ``version`` changed; None asks for the version an install would get.

        Raises:
            CatalogError: If the catalog cannot be read.
        """

    def facts(self, action: Action, packages: Sequence[Package]) -> dict[str, InstallerFacts]:
        """Return elevation facts for ``packages``, keyed by package id."""


class DependencyReader(Protocol):
    """Read a package's dependencies from its manifest (ADR-0022)."""

    def read(
        self, package_id: str, version: str | None = None, source: str | None = None
    ) -> CatalogEntry | None:
        """What the catalog says about one version, or None when it cannot be read."""
