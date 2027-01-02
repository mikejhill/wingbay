"""Ports for reading risky settings and the user's acknowledgements."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from wingbay.risks.models import RiskySetting


class SettingsProbe(Protocol):
    """Read the WinGet settings and policies that weaken WinGet's own checks."""

    def risky(self) -> tuple[RiskySetting, ...]:
        """The risky settings and policies that are on now; empty when none are.

        Raises:
            SettingsUnreadableError: If WinGet's settings cannot be read.
        """


class Acknowledgements(Protocol):
    """The risky settings the user has already been warned about and accepted."""

    def acknowledged(self) -> frozenset[str]:
        """Names the user accepted; empty when nothing is stored or it cannot be read."""

    def acknowledge(self, names: Iterable[str]) -> None:
        """Add ``names`` to the accepted ones.

        Raises:
            OSError: If the record cannot be written.
        """

    def clear(self) -> None:
        """Forget every acknowledgement, so each warning shows again.

        Raises:
            OSError: If the record cannot be removed.
        """
