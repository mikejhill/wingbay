"""Settings: the user's settings file and the folders Wingbay uses."""

from wingbay.settings.config import (
    DEFAULT_LOGS_KEEP,
    DEFAULT_THEME,
    DEFAULT_TYPE,
    Settings,
    SettingsLoader,
    SettingsWriter,
)
from wingbay.settings.errors import ConfigurationError
from wingbay.settings.paths import AppPaths

__all__ = [
    "DEFAULT_LOGS_KEEP",
    "DEFAULT_THEME",
    "DEFAULT_TYPE",
    "AppPaths",
    "ConfigurationError",
    "Settings",
    "SettingsLoader",
    "SettingsWriter",
]
