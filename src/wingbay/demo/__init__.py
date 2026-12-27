"""The demo world: synthetic packages for ``--demo`` and tests."""

from wingbay.demo.world import (
    FakeBrokerGateway,
    FakeCatalog,
    FakePins,
    FakeRunner,
    FakeSettingsProbe,
    FakeWorld,
    MemoryAcknowledgements,
    MemoryHistory,
)

__all__ = [
    "FakeBrokerGateway",
    "FakeCatalog",
    "FakePins",
    "FakeRunner",
    "FakeSettingsProbe",
    "FakeWorld",
    "MemoryAcknowledgements",
    "MemoryHistory",
]
