"""Release notes read through the real WinGet. Nothing here changes a package.

Run with ``uv run poe e2e``.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from dataclasses import replace

import pytest

from wingbay.packages import (
    BridgeCommand,
    BridgeProcess,
    PowerShellCatalog,
    ReleaseHistory,
)

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(sys.platform != "win32", reason="WinGet runs on Windows only"),
]

# A package whose manifests carry release notes, and two of its versions.
PACKAGE_ID = "AutoHotkey.AutoHotkey"
OLDER, NEWER = "2.0.34", "2.0.36"


@pytest.fixture(scope="module")
def catalog() -> Iterator[PowerShellCatalog]:
    bridge = BridgeProcess(BridgeCommand.build())
    try:
        yield PowerShellCatalog(bridge)
    finally:
        bridge.close()


def test_release_notes_of_each_version_come_from_its_own_manifest(
    catalog: PowerShellCatalog,
) -> None:
    found = next(p for p in catalog.search(PACKAGE_ID) if p.id == PACKAGE_ID)
    behind = replace(found, installed_version=OLDER, available_version=NEWER)

    versions = ReleaseHistory.between(behind, catalog.releases(found))
    notes = [catalog.release_notes(found, version) for version in versions]

    assert versions[0] == NEWER
    assert len(versions) > 1, "the versions in between are offered too"
    assert [n.version for n in notes] == list(versions)
    assert "StatusBarGetText" in (notes[0].text or "")
    assert NEWER in (notes[0].url or "")
    assert notes[1].text != notes[0].text
    assert catalog.release_notes(found, None).version is not None
