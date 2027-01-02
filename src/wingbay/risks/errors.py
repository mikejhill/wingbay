"""Errors raised while reading WinGet's settings."""

from __future__ import annotations

from wingbay.risks.models import RiskySetting
from wingbay.shared import AppError


class SettingsUnreadableError(AppError):
    """WinGet's settings could not be read; ``found`` is what was learned without them."""

    def __init__(self, found: tuple[RiskySetting, ...] = ()) -> None:
        super().__init__("WinGet's settings could not be read")
        self.found = found
