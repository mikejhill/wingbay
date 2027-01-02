"""Packages: what is installed, what the catalog offers, and what each installer needs."""

from wingbay.packages.adapters.bridge import (
    HELLO_TIMEOUT,
    BridgeCommand,
    BridgeProcess,
    PowerShellCatalog,
)
from wingbay.packages.adapters.manifest import WingetShow
from wingbay.packages.adapters.winget_read import WingetRead
from wingbay.packages.core.errors import CatalogError
from wingbay.packages.core.models import (
    Action,
    CatalogEntry,
    Dependency,
    ElevationRequirement,
    InstallerFacts,
    InstallerScope,
    InstallerType,
    Package,
    PackageDetails,
    ReleaseHistory,
    ReleaseNotes,
    WinGetVersion,
)
from wingbay.packages.core.ports import DependencyReader, PackageCatalog

__all__ = [
    "HELLO_TIMEOUT",
    "Action",
    "BridgeCommand",
    "BridgeProcess",
    "CatalogEntry",
    "CatalogError",
    "Dependency",
    "DependencyReader",
    "ElevationRequirement",
    "InstallerFacts",
    "InstallerScope",
    "InstallerType",
    "Package",
    "PackageCatalog",
    "PackageDetails",
    "PowerShellCatalog",
    "ReleaseHistory",
    "ReleaseNotes",
    "WinGetVersion",
    "WingetRead",
    "WingetShow",
]
