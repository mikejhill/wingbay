"""Shared builders and fixtures. Every package name here is fictitious."""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

from tests.support.builders import ProgressLog
from wingbay.backend.fake import FakeBrokerGateway, FakeCatalog, FakeRunner, FakeWorld
from wingbay.core.router import ElevationRouter
from wingbay.core.service import PackageService

# Coverage tracing and busy CI runners slow generation; the properties still run in full.
settings.register_profile("wingbay", deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.load_profile("wingbay")


@pytest.fixture(autouse=True)
def isolated_user_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep every test away from the real settings, logs, and old settings folder."""
    root = tmp_path / "profile"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(root / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(root / "state"))
    monkeypatch.setenv("APPDATA", str(root / "AppData" / "Roaming"))
    return root


@pytest.fixture
def progress() -> ProgressLog:
    """A progress sink that records events."""
    return ProgressLog()


@pytest.fixture
def world() -> FakeWorld:
    """A small deterministic synthetic world."""
    return FakeWorld.generate(40)


@pytest.fixture
def gateway(world: FakeWorld) -> FakeBrokerGateway:
    """A ready fake broker."""
    return FakeBrokerGateway(world)


@pytest.fixture
def service(world: FakeWorld, gateway: FakeBrokerGateway) -> PackageService:
    """A service over the fake backend with no delays."""
    return PackageService(FakeCatalog(world), FakeRunner(world), gateway, ElevationRouter())
