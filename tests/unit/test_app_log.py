"""The app's own log goes to a file, and quitting never waits for WinGet."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from wingbay.__main__ import AppLog, Backends
from wingbay.backend.fake import (
    FakeCatalog,
    FakeRunner,
    FakeSettingsProbe,
    FakeWorld,
    MemoryAcknowledgements,
)
from wingbay.core.ports import RiskySetting
from wingbay.core.service import PackageService


@pytest.fixture(autouse=True)
def root_logger() -> Iterator[None]:
    """Give the root logger its handlers back."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    root.handlers = []
    yield
    for handler in root.handlers:
        handler.close()
    root.handlers = handlers
    root.setLevel(level)


def test_records_go_to_the_file_and_not_the_terminal(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "logs" / AppLog.NAME
    AppLog.start(path, "warning")
    assert not path.exists(), "no file until there is something to write"

    logging.getLogger("wingbay.core.executor").warning("the broker refused")

    assert "WARNING wingbay.core.executor: the broker refused" in path.read_text("utf-8")
    assert capfd.readouterr() == ("", "")


def test_a_log_that_cannot_be_written_stays_silent(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("", encoding="utf-8")
    AppLog.start(blocked / AppLog.NAME, "warning")

    logging.getLogger("wingbay").warning("lost")

    assert capfd.readouterr() == ("", "")


def test_doctor_warns_about_risky_settings_without_failing() -> None:
    risk = RiskySetting("LocalManifestFiles", "--manifest", "do X", "Fix it.")
    other = RiskySetting("InstallerHashOverride", "--ignore-security-hash", "do Y", "Fix it.")
    service = PackageService(
        FakeCatalog(FakeWorld.generate(1)),
        FakeRunner(FakeWorld.generate(1)),
        settings_probe=FakeSettingsProbe(risk, other),
        acknowledgements=MemoryAcknowledgements("LocalManifestFiles"),
    )

    check = Backends.settings_check(service)

    assert check.ok
    assert check.warn
    assert check.detail == (
        "LocalManifestFiles is on (accepted); "
        "InstallerHashOverride is on (Wingbay asks before the next run)"
    )


def test_doctor_passes_quietly_without_risky_settings() -> None:
    service = PackageService(FakeCatalog(FakeWorld.generate(1)), FakeRunner(FakeWorld.generate(1)))

    check = Backends.settings_check(service)

    assert check.ok
    assert not check.warn
