"""The two WinGBay themes; both meet WCAG AA contrast for body text."""

from __future__ import annotations

from typing import Final

from textual.theme import Theme

DARK: Final = Theme(
    name="wingbay-dark",
    primary="#4FA3E0",
    secondary="#7AC7B7",
    accent="#F2B84B",
    warning="#F2B84B",
    error="#F0716A",
    success="#6CC490",
    foreground="#E6EAF0",
    background="#12161C",
    surface="#1A2029",
    panel="#232B36",
    dark=True,
)
LIGHT: Final = Theme(
    name="wingbay-light",
    primary="#1F6FB2",
    secondary="#2E8B7A",
    accent="#A86A00",
    warning="#A86A00",
    error="#B3261E",
    success="#2E7D4F",
    foreground="#1A1F27",
    background="#F7F8FA",
    surface="#FFFFFF",
    panel="#E8ECF1",
    dark=False,
)
BY_SETTING: Final = {"dark": DARK.name, "light": LIGHT.name}
