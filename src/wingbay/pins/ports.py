"""The port for reading and changing WinGet's pins."""

from __future__ import annotations

from typing import Protocol

from wingbay.packages import Package
from wingbay.pins.models import Pin, PinKind, PinOutcome


class PinStore(Protocol):
    """Read and change WinGet's pins; pins belong to the user, never the broker."""

    def pins(self) -> list[Pin]:
        """Return every pin.

        Raises:
            PinError: If the pins cannot be read.
        """

    def add(self, package: Package, kind: PinKind, version: str | None) -> PinOutcome:
        """Pin ``package``, replacing any pin it has."""

    def remove(self, pin: Pin) -> PinOutcome:
        """Remove ``pin``."""
