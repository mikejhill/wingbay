"""What the screens need from the app that shows them, so no screen imports the app."""

from __future__ import annotations

from typing import Protocol

from wingbay.core.service import PackageService
from wingbay.tui.desktop import Desktop


class AppHost(Protocol):
    """The part of the app its screens use; ``WingbayApp`` provides it."""

    service: PackageService
    desktop: Desktop

    def action_settings(self) -> None:
        """Open the Settings page."""

    def change_setting(self, table: str, key: str, value: str | int) -> bool:
        """Apply a setting and remember it; False when it was not saved."""
        ...
