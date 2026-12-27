"""Accepted risky WinGet settings: the file under the config folder, and the service's use of it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from wingbay.backend.fake import (
    FakeCatalog,
    FakeRunner,
    FakeSettingsProbe,
    FakeWorld,
    MemoryAcknowledgements,
)
from wingbay.config import AcknowledgementFile
from wingbay.core.planner import Request
from wingbay.core.ports import RiskySetting
from wingbay.core.service import PackageService
from wingbay.packages import Action
from wingbay.paths import AppPaths

MANIFESTS = RiskySetting("LocalManifestFiles", "--manifest", "do X", "Fix it.")
HASHES = RiskySetting("InstallerHashOverride", "--ignore-security-hash", "do Y", "Fix it.")


def test_the_file_lives_in_the_xdg_config_folder(tmp_path: Path) -> None:
    paths = AppPaths.resolve({"XDG_CONFIG_HOME": str(tmp_path)}, home=tmp_path / "home")

    assert paths.acknowledged_file == tmp_path / "wingbay" / "acknowledged.json"


def test_the_default_config_folder_is_dot_config(tmp_path: Path) -> None:
    paths = AppPaths.resolve({}, home=tmp_path)

    assert paths.acknowledged_file == tmp_path / ".config" / "wingbay" / "acknowledged.json"


def test_a_missing_file_accepts_nothing(tmp_path: Path) -> None:
    assert AcknowledgementFile(tmp_path / "none.json").acknowledged() == frozenset()


def test_names_are_added_and_kept(tmp_path: Path) -> None:
    file = AcknowledgementFile(tmp_path / "wingbay" / "acknowledged.json")

    file.acknowledge(["LocalManifestFiles"])
    file.acknowledge(["InstallerHashOverride", "LocalManifestFiles"])

    assert file.acknowledged() == {"LocalManifestFiles", "InstallerHashOverride"}
    data = json.loads(file.path.read_text(encoding="utf-8"))
    assert data == {"accepted": ["InstallerHashOverride", "LocalManifestFiles"]}


def test_names_an_earlier_version_wrote_still_count_and_move(tmp_path: Path) -> None:
    path = tmp_path / "acknowledged.json"
    path.write_text('{"winget_settings": ["LocalManifestFiles"]}', encoding="utf-8")
    file = AcknowledgementFile(path)

    file.acknowledge(["InstallerNotice"])

    assert file.acknowledged() == {"LocalManifestFiles", "InstallerNotice"}
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "accepted": ["InstallerNotice", "LocalManifestFiles"]
    }


@pytest.mark.parametrize(
    "text",
    ["not json", "[]", '{"winget_settings": "LocalManifestFiles"}', b"\xff".decode("latin-1")],
)
def test_an_unreadable_file_accepts_nothing(tmp_path: Path, text: str) -> None:
    path = tmp_path / "acknowledged.json"
    path.write_text(text, encoding="utf-8")

    assert AcknowledgementFile(path).acknowledged() == frozenset()


def test_only_string_names_count(tmp_path: Path) -> None:
    path = tmp_path / "acknowledged.json"
    path.write_text('{"winget_settings": ["LocalManifestFiles", 3, null]}', encoding="utf-8")

    assert AcknowledgementFile(path).acknowledged() == {"LocalManifestFiles"}


def test_a_file_that_cannot_be_written_raises(tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("", encoding="utf-8")

    with pytest.raises((FileExistsError, NotADirectoryError)):
        AcknowledgementFile(blocked / "acknowledged.json").acknowledge(["LocalManifestFiles"])


def service_with(*accepted: str, risks: tuple[RiskySetting, ...]) -> PackageService:
    world = FakeWorld.generate(10)
    return PackageService(
        FakeCatalog(world),
        FakeRunner(world),
        settings_probe=FakeSettingsProbe(*risks),
        acknowledgements=MemoryAcknowledgements(*accepted),
    )


def upgrade_request(service: PackageService) -> list[Request]:
    package = next(p for p in service.installed() if p.is_upgradable)
    return [Request(package, Action.UPGRADE)]


def test_a_proposal_carries_only_settings_not_yet_accepted() -> None:
    service = service_with("LocalManifestFiles", risks=(MANIFESTS, HASHES))

    proposal = service.propose(upgrade_request(service))

    assert proposal.risks == (HASHES,)
    assert service.revise(proposal, {}).risks == (HASHES,)


def test_accepting_records_each_name() -> None:
    service = service_with(risks=(MANIFESTS, HASHES))

    assert service.acknowledge((MANIFESTS, HASHES))
    assert service.propose(upgrade_request(service)).risks == ()


def test_a_failed_save_is_reported_not_raised() -> None:
    acknowledgements = MemoryAcknowledgements()
    acknowledgements.fail = True
    world = FakeWorld.generate(10)
    service = PackageService(
        FakeCatalog(world),
        FakeRunner(world),
        settings_probe=FakeSettingsProbe(MANIFESTS),
        acknowledgements=acknowledgements,
    )

    assert not service.acknowledge((MANIFESTS,))


def test_without_a_probe_nothing_is_risky() -> None:
    world = FakeWorld.generate(10)
    service = PackageService(FakeCatalog(world), FakeRunner(world))

    assert service.propose(upgrade_request(service)).risks == ()
    assert service.acknowledge((MANIFESTS,))
    assert service.acknowledged() == frozenset()
