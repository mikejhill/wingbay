"""Shared builders and fixtures. Every package name here is fictitious."""

from __future__ import annotations

import pytest
from hypothesis import HealthCheck, settings

from tests.support.builders import ProgressLog
from wingbay.backend.fake import FakeBrokerGateway, FakeCatalog, FakeRunner, FakeWorld
from wingbay.core.router import ElevationRouter
from wingbay.core.service import PackageService

# Coverage tracing and busy CI runners slow generation; the properties still run in full.
settings.register_profile("wingbay", deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.load_profile("wingbay")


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
