"""Packages, their installer facts, and what the catalog says about them."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Final

UNKNOWN_VERSION_MARKERS: Final = ("unknown", "<", ">")

MSSTORE_SOURCE: Final = "msstore"


class EnumParser:
    """Case-insensitive parsing of COM enum names into members."""

    @staticmethod
    def parse[E: StrEnum](enum_type: type[E], value: str | None, default: E) -> E:
        """Match ``value`` against member values, ignoring case."""
        if value is None:
            return default
        wanted = value.strip().lower()
        for member in enum_type:
            if member.value.lower() == wanted:
                return member
        return default


class Action(StrEnum):
    """What a plan item does to a package."""

    INSTALL = "install"
    UPGRADE = "upgrade"
    UNINSTALL = "uninstall"

    @property
    def label(self) -> str:
        """The action as a Title Case label, such as ``Upgrade``."""
        return self.value.capitalize()


class ElevationRequirement(StrEnum):
    """Installer elevation requirement, spelled as the WinGet COM API spells it."""

    UNKNOWN = "Unknown"
    ELEVATION_REQUIRED = "ElevationRequired"
    ELEVATION_PROHIBITED = "ElevationProhibited"
    ELEVATES_SELF = "ElevatesSelf"

    @classmethod
    def parse(cls, value: str | None) -> ElevationRequirement:
        """Return the member named by ``value``, or UNKNOWN for anything else."""
        return EnumParser.parse(cls, value, cls.UNKNOWN)


class InstallerScope(StrEnum):
    """Installer or installed scope, spelled as the WinGet COM API spells it."""

    UNKNOWN = "Unknown"
    USER = "User"
    SYSTEM = "System"

    @classmethod
    def parse(cls, value: str | None) -> InstallerScope:
        """Return the member named by ``value`` (``Machine`` means SYSTEM)."""
        if value is not None and value.strip().lower() == "machine":
            return cls.SYSTEM
        return EnumParser.parse(cls, value, cls.UNKNOWN)

    @property
    def cli_value(self) -> str | None:
        """Return the value WinGet's ``--scope`` option takes, if any."""
        return {InstallerScope.USER: "user", InstallerScope.SYSTEM: "machine"}.get(self)


class InstallerType(StrEnum):
    """Installer technology, spelled as the WinGet COM API spells it."""

    UNKNOWN = "Unknown"
    INNO = "Inno"
    WIX = "Wix"
    MSI = "Msi"
    NULLSOFT = "Nullsoft"
    ZIP = "Zip"
    MSIX = "Msix"
    EXE = "Exe"
    BURN = "Burn"
    MSSTORE = "MSStore"
    PORTABLE = "Portable"
    FONT = "Font"

    @classmethod
    def parse(cls, value: str | None) -> InstallerType:
        """Return the member named by ``value``, or UNKNOWN for anything else."""
        return EnumParser.parse(cls, value, cls.UNKNOWN)


@dataclass(frozen=True, slots=True)
class PackageDetails:
    """What a package is, from its catalog manifest; every field may be missing."""

    description: str | None = None
    publisher: str | None = None
    homepage: str | None = None
    license: str | None = None
    license_url: str | None = None

    @property
    def license_text(self) -> str | None:
        """The license name and its link, as far as the manifest gives them."""
        if self.license is not None and self.license_url is not None:
            return f"{self.license} ({self.license_url})"
        return self.license if self.license is not None else self.license_url

    @property
    def is_empty(self) -> bool:
        """Whether the catalog had nothing to say, as for local-only packages."""
        return all(
            value is None
            for value in (
                self.description,
                self.publisher,
                self.homepage,
                self.license,
                self.license_url,
            )
        )


@dataclass(frozen=True, slots=True)
class Package:
    """One package as the catalog reports it."""

    id: str
    name: str
    installed_version: str | None = None
    available_version: str | None = None
    source: str | None = None
    pinned: bool = False
    # The newest catalog version when WinGet hides the update, as it does for pins.
    newer_version: str | None = None

    def __post_init__(self) -> None:
        """Reject packages without an identity."""
        if not self.id.strip():
            msg = "Package id must not be empty"
            raise ValueError(msg)

    @property
    def is_installed(self) -> bool:
        """True when a version of the package is installed."""
        return self.installed_version is not None

    @property
    def is_upgradable(self) -> bool:
        """True when a newer version is available for an installed package."""
        return self.is_installed and self.available_version is not None

    @property
    def has_unknown_version(self) -> bool:
        """True when WinGet cannot tell which version is installed."""
        if self.installed_version is None:
            return False
        text = self.installed_version.strip().lower()
        return not text or text.startswith(UNKNOWN_VERSION_MARKERS)

    @property
    def is_local_only(self) -> bool:
        """True for entries that no configured source provides (ARP or MSIX only)."""
        return self.source is None

    @property
    def is_msstore(self) -> bool:
        """True for packages from the Microsoft Store source."""
        return (self.source or "").lower() == MSSTORE_SOURCE


@dataclass(frozen=True, slots=True)
class InstallerFacts:
    """Elevation facts for one package, read from the WinGet COM API."""

    elevation: ElevationRequirement = ElevationRequirement.UNKNOWN
    scope: InstallerScope = InstallerScope.UNKNOWN
    installer_type: InstallerType = InstallerType.UNKNOWN
    nested_type: InstallerType = InstallerType.UNKNOWN
    installed_scope: InstallerScope = InstallerScope.UNKNOWN
    installed_type: InstallerType = InstallerType.UNKNOWN
    source: str | None = None
    # False when WinGet would find no installer for this PC (scope, architecture,
    # or installer type); the run would fail with 0x8A150010.
    has_installer: bool = True

    @property
    def effective_type(self) -> InstallerType:
        """The installer that actually runs: the nested one inside a zip."""
        if (
            self.installer_type is InstallerType.ZIP
            and self.nested_type is not InstallerType.UNKNOWN
        ):
            return self.nested_type
        return self.installer_type

    @property
    def is_msstore(self) -> bool:
        """True for packages from the Microsoft Store source."""
        return (self.source or "").lower() == MSSTORE_SOURCE


@dataclass(frozen=True, slots=True)
class Dependency:
    """A package another package's installer needs first, as its manifest says."""

    id: str
    minimum: str | None = None


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    """What ``winget show`` says about one package version (ADR-0022)."""

    id: str
    name: str
    version: str | None = None
    source: str | None = None
    dependencies: tuple[Dependency, ...] = ()
    # Dependencies Wingbay cannot plan as steps: Windows features, libraries,
    # and external ones, by kind.
    others: tuple[str, ...] = ()
    # The site WinGet downloads the installer for this PC from, with the owner on a
    # host that serves anyone's files; None when it is unknown (ADR-0042).
    download_site: str | None = None


class WinGetVersion:
    """Compare package versions roughly as WinGet does: dotted parts, numbers first."""

    PART: Final = re.compile(r"(\d+)(.*)")

    @classmethod
    def key(cls, version: str) -> tuple[tuple[int, str], ...]:
        """A sort key; trailing zero parts do not count."""
        parts: list[tuple[int, str]] = []
        for part in version.strip().lstrip("vV").split("."):
            match = cls.PART.fullmatch(part)
            parts.append((int(match[1]), match[2].lower()) if match else (-1, part.lower()))
        while parts and parts[-1] == (0, ""):
            parts.pop()
        return tuple(parts)

    @classmethod
    def at_least(cls, version: str, minimum: str) -> bool:
        """True when ``version`` is ``minimum`` or newer."""
        return cls.key(version) >= cls.key(minimum)


@dataclass(frozen=True, slots=True)
class ReleaseNotes:
    """What one version changed, as far as its manifest says."""

    version: str | None
    text: str | None = None
    url: str | None = None

    @property
    def is_empty(self) -> bool:
        """Whether the manifest has neither notes nor a link to them."""
        return self.text is None and self.url is None


@dataclass(frozen=True, slots=True)
class ReleaseHistory:
    """Release notes of the versions an upgrade moves through, newest first."""

    LIMIT: ClassVar[int] = 10

    releases: tuple[ReleaseNotes, ...] = ()
    # Versions between the installed one and the oldest listed one.
    older: int = 0

    @staticmethod
    def target(package: Package) -> str | None:
        """The version whose notes matter most; None when it is not known yet."""
        return package.available_version or package.newer_version or package.installed_version

    @classmethod
    def skips_versions(cls, package: Package) -> bool:
        """Whether an upgrade of ``package`` may pass over versions in between."""
        installed = package.installed_version
        return (
            installed is not None
            and not package.has_unknown_version
            and cls.target(package) not in {None, installed}
        )

    @classmethod
    def between(cls, package: Package, offered: Iterable[str]) -> tuple[str, ...]:
        """The ``offered`` versions after the installed one up to the target, newest first."""
        target, installed = cls.target(package), package.installed_version
        if target is None or installed is None:
            return ()
        low, high = WinGetVersion.key(installed), WinGetVersion.key(target)
        keyed = {WinGetVersion.key(version): version for version in offered}
        inside = {key: version for key, version in keyed.items() if low < key < high}
        return (target, *(inside[key] for key in sorted(inside, reverse=True)))
