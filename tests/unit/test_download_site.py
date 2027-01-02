"""Where an installer comes from (ADR-0042). Every package here is fictitious."""

from __future__ import annotations

import pytest

from tests.support.builders import package
from wingbay.demo import FakeBrokerGateway, FakeCatalog, FakeManifests, FakeRunner, FakeWorld
from wingbay.packages import CatalogEntry
from wingbay.packages.adapters.download_site import DownloadSite
from wingbay.packages.adapters.manifest import ShowParser
from wingbay.runs import BrokerState, PackageService

SHOW = """\
Found Contoso Viewer [Contoso.Viewer]
Version: 2.0.0
Publisher: Contoso
Description:
  A viewer.
  Installer Url: https://claimed.example/setup.exe
Installer:
  Installer Type: nullsoft
  Installer Url: https://downloads.contoso.example/viewer/2.0.0/setup.exe
  Installer SHA256: 00
"""


@pytest.mark.parametrize(
    ("url", "site"),
    [
        ("https://downloads.contoso.example/v2/setup.exe", "downloads.contoso.example"),
        ("https://Downloads.Contoso.Example:8443/a.exe", "downloads.contoso.example"),
        ("https://contoso.example@fabrikam.example/a.exe", "fabrikam.example"),
        ("https://github.com/contoso/viewer/releases/a.exe", "github.com/contoso/viewer"),
        ("https://www.github.com/contoso/viewer/a.exe", "www.github.com/contoso/viewer"),
        ("https://github.com.fabrikam.example/contoso/a.exe", "github.com.fabrikam.example"),
        ("https://storage.googleapis.com/contoso/v2/a.exe", "storage.googleapis.com/contoso"),
        ("https://c\u043entoso.example/a.exe", "xn--cntoso-wqf.example"),
    ],
)
def test_the_site_says_who_controls_the_file(url: str, site: str) -> None:
    assert DownloadSite.of(url) == site


@pytest.mark.parametrize("url", ["", "setup.exe", "https://", "https://[broken/a.exe"])
def test_an_address_without_a_host_has_no_site(url: str) -> None:
    assert DownloadSite.of(url) is None


def test_show_gives_the_installer_site_not_one_the_description_claims() -> None:
    entry = ShowParser.parse(SHOW)

    assert entry is not None
    assert entry.download_site == "downloads.contoso.example"


def test_show_without_an_installer_for_this_pc_has_no_site() -> None:
    text = SHOW.split("  Installer Type", maxsplit=1)[0] + "  No applicable installer found\n"

    entry = ShowParser.parse(text)

    assert entry is not None
    assert entry.download_site is None


def service(manifests: FakeManifests | None) -> PackageService:
    world = FakeWorld()
    return PackageService(
        FakeCatalog(world),
        FakeRunner(world),
        FakeBrokerGateway(world, BrokerState.READY),
        dependency_reader=manifests,
    )


def test_the_service_reads_the_site_from_the_manifest() -> None:
    manifests = FakeManifests(
        [CatalogEntry("Contoso.Viewer", "Viewer", download_site="downloads.contoso.example")]
    )

    site = service(manifests).download_site(package("Contoso.Viewer"))

    assert site == "downloads.contoso.example"


@pytest.mark.parametrize(
    "manifests", [None, FakeManifests(), FakeManifests([CatalogEntry("Contoso.Viewer", "Viewer")])]
)
def test_an_unreadable_manifest_has_no_site(manifests: FakeManifests | None) -> None:
    assert service(manifests).download_site(package("Contoso.Viewer")) is None
