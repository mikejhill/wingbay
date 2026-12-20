"""The Textual application: themes, global keys, and the first screen."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import ClassVar, Final

from textual.app import App
from textual.binding import Binding, BindingType

from wingbay import labels
from wingbay.core.service import PackageService
from wingbay.exceptions import ConfigurationError
from wingbay.tui.desktop import Desktop
from wingbay.tui.screens.help import HelpScreen
from wingbay.tui.screens.main import MainScreen
from wingbay.tui.themes import BY_SETTING, DARK, THEMES

# Long enough to read a file path.
NOTICE_SECONDS: Final = 10


class WingbayApp(App[int]):
    """Keyboard-driven bulk WinGet manager."""

    CSS_PATH = "app.tcss"
    TITLE = "WinGBay"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("question_mark", "help", "Help"),
        Binding("t", "toggle_theme", "Theme", show=False),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(  # noqa: PLR0913 - each option is one thing the caller may wire
        self,
        service: PackageService,
        *,
        theme_name: str = "dark",
        demo: bool = False,
        desktop: Desktop | None = None,
        save_theme: Callable[[str], None] | None = None,
        notices: Sequence[str] = (),
    ) -> None:
        """Set up the app.

        Args:
            service: Reads and changes packages.
            theme_name: The theme to start with, as the settings file names it.
            demo: Whether the packages are synthetic.
            desktop: The clipboard and file opener.
            save_theme: Remembers a theme the user picks; None keeps it for this run only.
            notices: Warnings to show once the app starts.
        """
        super().__init__()
        self.service = service
        self.demo = demo
        self.desktop = desktop or Desktop()
        self._theme_setting = theme_name
        self._save_theme = save_theme
        self._notices = tuple(notices)
        for theme in THEMES:
            self.register_theme(theme)

    def on_mount(self) -> None:
        """Apply the configured theme and show the main screen."""
        self.theme = BY_SETTING.get(self._theme_setting, DARK.name)
        if self.demo:
            self.sub_title = labels.DEMO_SUBTITLE
        self.push_screen(MainScreen())
        for notice in self._notices:
            self.notify(notice, severity="warning", timeout=NOTICE_SECONDS, markup=False)

    def action_help(self) -> None:
        """Show the keys for the current screen."""
        if not isinstance(self.screen, HelpScreen):
            self.push_screen(HelpScreen(type(self.screen).__name__))

    def action_toggle_theme(self) -> None:
        """Cycle through the themes (dark, light, black, then dark again) and remember it."""
        names = [theme.name for theme in THEMES]
        current = names.index(self.theme) if self.theme in names else -1
        self.theme = names[(current + 1) % len(names)]
        if self._save_theme is None:
            return
        setting = next(key for key, name in BY_SETTING.items() if name == self.theme)
        try:
            self._save_theme(setting)
        except ConfigurationError as err:
            self.notify(
                f"The theme lasts until you quit: {err}",
                severity="warning",
                timeout=NOTICE_SECONDS,
                markup=False,
            )
