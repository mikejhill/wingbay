"""The Textual application: themes, global keys, and the first screen."""

from __future__ import annotations

from typing import ClassVar

from textual.app import App
from textual.binding import Binding, BindingType

from wingbay import labels
from wingbay.core.service import PackageService
from wingbay.tui.desktop import Desktop
from wingbay.tui.screens.help import HelpScreen
from wingbay.tui.screens.main import MainScreen
from wingbay.tui.themes import BY_SETTING, DARK, THEMES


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

    def __init__(
        self,
        service: PackageService,
        *,
        theme_name: str = "dark",
        demo: bool = False,
        desktop: Desktop | None = None,
    ) -> None:
        super().__init__()
        self.service = service
        self.demo = demo
        self.desktop = desktop or Desktop()
        self._theme_setting = theme_name
        for theme in THEMES:
            self.register_theme(theme)

    def on_mount(self) -> None:
        """Apply the configured theme and show the main screen."""
        self.theme = BY_SETTING.get(self._theme_setting, DARK.name)
        if self.demo:
            self.sub_title = labels.DEMO_SUBTITLE
        self.push_screen(MainScreen())

    def action_help(self) -> None:
        """Show the keys for the current screen."""
        if not isinstance(self.screen, HelpScreen):
            self.push_screen(HelpScreen(type(self.screen).__name__))

    def action_toggle_theme(self) -> None:
        """Cycle through the themes: dark, light, black, then dark again."""
        names = [theme.name for theme in THEMES]
        current = names.index(self.theme) if self.theme in names else -1
        self.theme = names[(current + 1) % len(names)]
