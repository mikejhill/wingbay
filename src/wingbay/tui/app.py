"""The Textual application: themes, global keys, and the first screen."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import ClassVar, Final, override

from textual import events
from textual.app import App
from textual.binding import Binding, BindingType
from textual.notifications import SeverityLevel
from textual.scrollbar import ScrollBar
from textual.widgets import Input

from wingbay import messages
from wingbay.config import DEFAULT_TYPE
from wingbay.core.service import PackageService
from wingbay.exceptions import ConfigurationError
from wingbay.tui.desktop import Desktop
from wingbay.tui.model import TypeFilter
from wingbay.tui.screens.help import HelpScreen
from wingbay.tui.screens.main import MainScreen
from wingbay.tui.themes import BY_SETTING, DARK, THEMES
from wingbay.tui.widgets import Interruptible, MessageLine, SolidScrollBar, say

# Long enough to read a file path.
NOTICE_SECONDS: Final = 10
# A second Ctrl+C within this time quits.
QUIT_SECONDS: Final = 2.0
ScrollBar.renderer = SolidScrollBar


class WingbayApp(App[int]):
    """Keyboard-driven bulk WinGet manager."""

    CSS_PATH = "app.tcss"
    TITLE = "WinGBay"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("question_mark", "help", "Help"),
        Binding("t", "toggle_theme", "Theme", show=False),
        Binding("q", "quit", "Quit"),
        # Priority, so it works from every widget and dialog.
        Binding("ctrl+c", "interrupt", "Interrupt", show=False, priority=True),
    ]

    def __init__(  # noqa: PLR0913 - each option is one thing the caller may wire
        self,
        service: PackageService,
        *,
        theme_name: str = "dark",
        demo: bool = False,
        desktop: Desktop | None = None,
        default_type: str = DEFAULT_TYPE,
        save_setting: Callable[[str, str], None] | None = None,
        release: Callable[[], None] | None = None,
        notices: Sequence[str] = (),
    ) -> None:
        """Set up the app.

        Args:
            service: Reads and changes packages.
            theme_name: The theme to start with, as the settings file names it.
            demo: Whether the packages are synthetic.
            desktop: The clipboard and file opener.
            default_type: The Type filter to start with, as the settings file names it.
            save_setting: Remembers a ``[ui]`` setting by key; None keeps it for this run only.
            release: Ends background reads when the app closes, so quitting never waits.
            notices: Warnings to show once the app starts.
        """
        super().__init__()
        self.service = service
        self.demo = demo
        self.desktop = desktop or Desktop()
        self._theme_setting = theme_name
        self._default_type = default_type
        self._save_setting = save_setting
        self._release = release
        self._interrupted_at = -QUIT_SECONDS
        self._notices = tuple(notices)
        for theme in THEMES:
            self.register_theme(theme)

    def on_mount(self) -> None:
        """Apply the configured theme and show the main screen."""
        self.theme = BY_SETTING.get(self._theme_setting, DARK.name)
        if self.demo:
            self.sub_title = messages.DEMO_SUBTITLE
        self.push_screen(MainScreen(TypeFilter(self._default_type)))
        if self._notices:
            text = "\n".join(self._notices)
            self.notify(text, severity="warning", timeout=NOTICE_SECONDS, markup=False)

    def on_unmount(self) -> None:
        """End background reads; Python waits for their threads before it exits."""
        if self._release is not None:
            self._release()

    @override
    async def on_event(self, event: events.Event) -> None:
        """A key clears the message line, and Escape the popup; then the key does its job."""
        if isinstance(event, events.Key):
            for line in self.screen.query(MessageLine):
                line.clear()
            if event.key == "escape":
                self.clear_notifications()
        await super().on_event(event)

    @override
    def notify(
        self,
        message: str,
        *,
        title: str = "",
        severity: SeverityLevel = "information",
        timeout: float | None = None,
        markup: bool = True,
    ) -> None:
        """Show a popup for a problem: one at a time, so popups never stack (UX-35)."""
        self.clear_notifications()
        super().notify(message, title=title, severity=severity, timeout=timeout, markup=markup)

    def action_interrupt(self) -> None:
        """Ctrl+C: copy selected text, else interrupt a run; twice in a row quits."""
        if self._copied_selection():
            return
        now = time.monotonic()
        again = now - self._interrupted_at <= QUIT_SECONDS
        self._interrupted_at = now
        run = next((s for s in self.screen_stack if isinstance(s, Interruptible)), None)
        if run is not None:
            run.interrupt()
        if again:
            self.exit()
            return
        text = messages.QUIT_AGAIN if run is None else messages.INTERRUPTED
        say(self, text)

    def _copied_selection(self) -> bool:
        """Copy the selected text, if any, as Ctrl+C does elsewhere."""
        focused = self.focused
        text = focused.selected_text if isinstance(focused, Input) else ""
        text = text or self.screen.get_selected_text() or ""
        if text:
            self.desktop.copy(self.screen.app, text)
            self.screen.clear_selection()
        return bool(text)

    def save_default_type(self, kind: TypeFilter) -> None:
        """Start on ``kind`` from now on."""
        if self._save("default_type", kind.value):
            say(self, f"WinGBay now starts on {kind.label}.")

    def action_help(self) -> None:
        """Show the keys for the current screen."""
        if not isinstance(self.screen, HelpScreen):
            self.push_screen(HelpScreen(type(self.screen).__name__))

    def action_toggle_theme(self) -> None:
        """Cycle through the themes (dark, light, black, then dark again) and remember it."""
        names = [theme.name for theme in THEMES]
        current = names.index(self.theme) if self.theme in names else -1
        self.theme = names[(current + 1) % len(names)]
        self._save("theme", next(key for key, name in BY_SETTING.items() if name == self.theme))

    def _save(self, key: str, value: str) -> bool:
        """Remember a setting; say so when it cannot be saved."""
        if self._save_setting is None:
            return False
        try:
            self._save_setting(key, value)
        except ConfigurationError as err:
            self.notify(
                f"This was not saved for next time: {err}",
                severity="warning",
                timeout=NOTICE_SECONDS,
                markup=False,
            )
            return False
        return True
