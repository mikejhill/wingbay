"""The Textual application: themes, global keys, and the first screen."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import ClassVar, Final, override

from textual import events
from textual.app import App
from textual.binding import Binding, BindingType
from textual.notifications import Notification, SeverityLevel
from textual.scrollbar import ScrollBar
from textual.widgets import Input

from wingbay import messages
from wingbay.config import DEFAULT_TYPE
from wingbay.core.ports import BrokerAdmin
from wingbay.core.router import ElevationRouter, UnknownRoutePolicy
from wingbay.core.service import PackageService
from wingbay.exceptions import ConfigurationError
from wingbay.tui.desktop import Desktop
from wingbay.tui.model import TypeFilter
from wingbay.tui.preferences import Preferences
from wingbay.tui.screens.help import HelpScreen
from wingbay.tui.screens.main import MainScreen
from wingbay.tui.themes import BY_SETTING, DARK, THEMES
from wingbay.tui.widgets import Interruptible, MessageLine, SolidScrollBar, say

# A second Ctrl+C within this time quits.
QUIT_SECONDS: Final = 2.0
# A problem stays until it is dismissed; Textual needs some timeout, so a day.
PROBLEM_SECONDS: Final = 86_400.0

logger = logging.getLogger(__name__)
ScrollBar.renderer = SolidScrollBar


@dataclass(slots=True)
class Problem:
    """A popup waiting to be read, and how many times it came."""

    message: str
    severity: SeverityLevel
    markup: bool
    count: int = 1


class WingbayApp(App[int]):
    """Keyboard-driven bulk WinGet manager."""

    CSS_PATH = "app.tcss"
    TITLE = "Wingbay"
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
        save_setting: Callable[[str, str, str | int], None] | None = None,
        release: Callable[[], None] | None = None,
        notices: Sequence[str] = (),
        preferences: Preferences | None = None,
        broker: BrokerAdmin | None = None,
    ) -> None:
        """Set up the app.

        Args:
            service: Reads and changes packages.
            theme_name: The theme to start with, as the settings file names it.
            demo: Whether the packages are synthetic.
            desktop: The clipboard and file opener.
            default_type: The Type filter to start with, as the settings file names it.
            save_setting: Remembers a setting by table, key, and value; None keeps it
                for this run only.
            release: Ends background reads when the app closes, so quitting never waits.
            notices: Warnings to show once the app starts, one popup each.
            preferences: What the Settings page shows; the theme and type above by default.
            broker: Installs and removes the broker from Settings; None hides those rows.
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
        self.preferences = preferences or Preferences(theme=theme_name, default_type=default_type)
        self.broker = broker
        # Problems not yet dismissed, oldest first; the first one is on screen (UX-35).
        self.problems: list[Problem] = []
        self._shown = ""
        for theme in THEMES:
            self.register_theme(theme)

    def on_mount(self) -> None:
        """Apply the configured theme and show the main screen."""
        self.theme = BY_SETTING.get(self._theme_setting, DARK.name)
        if self.demo:
            self.sub_title = messages.DEMO_SUBTITLE
        self.push_screen(MainScreen(TypeFilter(self._default_type)))
        for notice in self._notices:
            self.notify(notice, severity="warning", markup=False)

    def on_unmount(self) -> None:
        """End background reads; Python waits for their threads before it exits."""
        if self._release is not None:
            self._release()

    @override
    async def on_event(self, event: events.Event) -> None:
        """A key clears the message line. While a problem shows, Escape only dismisses it."""
        if isinstance(event, events.Key):
            for line in self.screen.query(MessageLine):
                line.clear()
            if event.key == "escape" and self.problems:
                event.stop()
                event.prevent_default()
                self.dismiss_problem()
                return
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
        """Queue a problem; it shows once the ones before it are dismissed (UX-35).

        Problems never time out or replace each other, and a repeat of one that is
        waiting only counts up. Each is also written to the log.
        """
        del title, timeout
        logger.log(logging.ERROR if severity == "error" else logging.WARNING, "Shown: %s", message)
        same = next((p for p in self.problems if p.message == message), None)
        if same is not None:
            same.count += 1
        else:
            self.problems.append(Problem(message, severity, markup))
        self._show_problem()

    def dismiss_problem(self) -> None:
        """Dismiss the problem on screen and show the next one."""
        if self.problems:
            self.problems.pop(0)
        self._show_problem()

    @override
    def _unnotify(self, notification: Notification, refresh: bool = True) -> None:
        """A click on the popup dismisses that problem."""
        super()._unnotify(notification, refresh=refresh)
        if self.problems and notification.message == self._shown:
            self.problems.pop(0)
            self.call_later(self._show_problem)

    def _show_problem(self) -> None:
        """Put the oldest waiting problem on screen, with how many wait behind it."""
        self._notifications.clear()
        self._shown = ""
        if self.problems:
            first = self.problems[0]
            text = first.message if first.count == 1 else f"{first.message} ({first.count} times)"
            title = f"1 of {len(self.problems)}" if len(self.problems) > 1 else ""
            self._shown = text
            shown = Notification(text, title, first.severity, PROBLEM_SECONDS, markup=first.markup)
            self._notifications.add(shown)
        self._refresh_notifications()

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
        if self._save("ui", "default_type", kind.value):
            self.preferences.default_type = kind.value
            say(self, f"Wingbay now starts on {kind.label}.")

    def action_settings(self) -> None:
        """Open the Settings page."""
        # Imported here: the page reaches back to this app, so a top-level import is a cycle.
        from wingbay.tui.screens.settings import SettingsScreen  # noqa: PLC0415

        if not isinstance(self.screen, SettingsScreen):
            self.push_screen(SettingsScreen(self.preferences, self.broker))

    def change_setting(self, table: str, key: str, value: str | int) -> bool:
        """Apply a setting from the Settings page and remember it; False when it was not saved.

        The theme and the route for unknown elevation apply at once; the rest at the
        next start. Nothing changes when the file cannot be saved.
        """
        if not self._save(table, key, value, now=True):
            return False
        if (table, key) == ("ui", "theme") and isinstance(value, str):
            self.theme = BY_SETTING.get(value, DARK.name)
        elif (table, key) == ("routing", "unknown") and isinstance(value, str):
            self.service.router = ElevationRouter(UnknownRoutePolicy(value))
        return True

    def action_help(self) -> None:
        """Show the keys for the current screen."""
        if not isinstance(self.screen, HelpScreen):
            self.push_screen(HelpScreen(type(self.screen).__name__))

    def action_toggle_theme(self) -> None:
        """Cycle through the themes (dark, light, black, then dark again) and remember it."""
        names = [theme.name for theme in THEMES]
        current = names.index(self.theme) if self.theme in names else -1
        self.theme = names[(current + 1) % len(names)]
        setting = next(key for key, name in BY_SETTING.items() if name == self.theme)
        self.preferences.theme = setting
        self._save("ui", "theme", setting)

    def _save(self, table: str, key: str, value: str | int, *, now: bool = False) -> bool:
        """Remember a setting; say so when it cannot be saved.

        With ``now``, a session without a settings file still takes the change.
        """
        if self._save_setting is None:
            return now
        try:
            self._save_setting(table, key, value)
        except ConfigurationError as err:
            self.notify(
                f"This was not saved for next time: {err}",
                severity="warning",
                markup=False,
            )
            return False
        return True
