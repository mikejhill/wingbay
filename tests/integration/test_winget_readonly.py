"""Read-only checks against the real WinGet module on this machine.

Run with ``uv run poe integration``. These tests only list, search, and read
installer facts; nothing here installs, upgrades, or uninstalls a package.
Assertions are about shape, never about which packages a machine has.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator

import pytest

from wingbay.backend.bridge import BridgeCommand, BridgeProcess, PowerShellCatalog
from wingbay.models import Action, ElevationRequirement

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform != "win32", reason="WinGet runs on Windows only"),
]


@pytest.fixture(scope="module")
def catalog() -> Iterator[PowerShellCatalog]:
    bridge = BridgeProcess(BridgeCommand.build())
    try:
        yield PowerShellCatalog(bridge)
    finally:
        bridge.close()


def test_installed_packages_are_listed(catalog: PowerShellCatalog) -> None:
    packages = catalog.installed()

    assert packages, "every Windows machine has at least App Installer installed"
    assert all(p.id and p.name for p in packages)
    assert len({p.id for p in packages}) == len(packages)


def test_search_finds_app_installer(catalog: PowerShellCatalog) -> None:
    results = catalog.search("Microsoft.AppInstaller")

    assert any(p.id == "Microsoft.AppInstaller" for p in results)


def test_facts_are_read_for_upgradable_packages(catalog: PowerShellCatalog) -> None:
    upgradable = [p for p in catalog.installed() if p.is_upgradable and p.source == "winget"][:5]
    if not upgradable:
        pytest.skip("nothing on this machine has a winget upgrade")

    facts = catalog.facts(Action.UPGRADE, upgradable)

    assert set(facts) <= {p.id for p in upgradable}
    assert all(isinstance(f.elevation, ElevationRequirement) for f in facts.values())
