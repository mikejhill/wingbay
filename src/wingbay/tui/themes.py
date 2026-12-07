"""The three WinGBay themes; each meets WCAG AA contrast for body text."""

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
# OLED black: every container color and its lighter and darker shades is pure
# black, so no grey panel ever lights a pixel. Accents match the dark theme.
_PURE_BLACK: Final = "#000000"
_CONTAINERS: Final = ("background", "surface", "panel", "boost")
_SHADES: Final = range(1, 4)
BLACK: Final = Theme(
    name="wingbay-black",
    primary="#4FA3E0",
    secondary="#7AC7B7",
    accent="#F2B84B",
    warning="#F2B84B",
    error="#F0716A",
    success="#6CC490",
    foreground="#FFFFFF",
    background=_PURE_BLACK,
    surface=_PURE_BLACK,
    panel=_PURE_BLACK,
    boost=_PURE_BLACK,
    dark=True,
    variables={
        **{
            f"{name}-{way}-{shade}": _PURE_BLACK
            for name in _CONTAINERS
            for way in ("lighten", "darken")
            for shade in _SHADES
        },
        "surface-active": _PURE_BLACK,
        "footer-background": _PURE_BLACK,
        "scrollbar-background": _PURE_BLACK,
        "scrollbar-background-hover": _PURE_BLACK,
        "scrollbar-background-active": _PURE_BLACK,
        "scrollbar-corner-color": _PURE_BLACK,
        # A thin outline keeps unfocused inputs findable on black.
        "border-blurred": "#5A6573",
    },
)
THEMES: Final = (DARK, LIGHT, BLACK)
BY_SETTING: Final = {"dark": DARK.name, "light": LIGHT.name, "black": BLACK.name}
