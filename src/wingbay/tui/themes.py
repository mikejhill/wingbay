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
# OLED black: the screen and table bodies stay pure black, so most pixels are
# off, while the chrome is lifted just enough to separate: inputs and dialogs on
# a near-black surface, and the title bar, table headers, status line, and footer
# on a dark grey panel. Borders and the blurred cursor stay visible on black.
# Accents match the dark theme.
BLACK_BACKGROUND: Final = "#000000"
BLACK_SURFACE: Final = "#0D0D0D"
BLACK_PANEL: Final = "#161616"
BLACK: Final = Theme(
    name="wingbay-black",
    primary="#4FA3E0",
    secondary="#7AC7B7",
    accent="#F2B84B",
    warning="#F2B84B",
    error="#F0716A",
    success="#6CC490",
    foreground="#FFFFFF",
    background=BLACK_BACKGROUND,
    surface=BLACK_SURFACE,
    panel=BLACK_PANEL,
    dark=True,
    variables={
        "footer-background": BLACK_PANEL,
        "scrollbar-background": BLACK_BACKGROUND,
        "scrollbar-background-hover": BLACK_BACKGROUND,
        "scrollbar-background-active": BLACK_BACKGROUND,
        "scrollbar-corner-color": BLACK_BACKGROUND,
        # Unfocused borders and the cursor of an unfocused table stay findable.
        "border-blurred": "#5A6573",
        "block-cursor-blurred-background": "#2A4A66",
    },
)
THEMES: Final = (DARK, LIGHT, BLACK)
BY_SETTING: Final = {"dark": DARK.name, "light": LIGHT.name, "black": BLACK.name}
