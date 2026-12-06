"""User settings from the per-user config.toml; every key is optional."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from wingbay.core.router import UnknownRoutePolicy
from wingbay.exceptions import ConfigurationError

APP_FOLDER: Final = "WinGBay"
CONFIG_NAME: Final = "config.toml"
THEMES: Final = ("dark", "light")
KNOWN: Final = {
    "routing": {"unknown"},
    "ui": {"theme"},
    "broker": {"sources"},
    "bridge": {"module_path"},
}
EXAMPLE: Final = """\
# WinGBay settings. Every key is optional.

[routing]
# Where items with no elevation data go: "user", "admin", or "ask".
unknown = "user"

[ui]
# "dark" or "light".
theme = "dark"

[broker]
# Sources the elevated broker may install from. The broker also enforces
# its own allowlist in %ProgramFiles%\\WinGBay\\allowlist.json.
sources = ["winget"]

[bridge]
# Path of Microsoft.WinGet.Client.psd1; the newest installed copy when unset.
# module_path = "C:\\\\path\\\\to\\\\Microsoft.WinGet.Client.psd1"
"""


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated settings with defaults."""

    unknown_route: UnknownRoutePolicy = UnknownRoutePolicy.USER
    theme: str = "dark"
    broker_sources: tuple[str, ...] = ("winget",)
    module_path: str | None = None
    path: Path | None = field(default=None, compare=False)


class SettingsLoader:
    """Find, read, and validate the settings file."""

    @staticmethod
    def default_path() -> Path:
        """The per-user settings file path."""
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_FOLDER / CONFIG_NAME

    @classmethod
    def load(cls, path: Path | None = None) -> Settings:
        """Return settings from ``path`` (or the default path), or defaults if absent.

        Raises:
            ConfigurationError: If the file is not valid TOML or a value is wrong.
        """
        target = path or cls.default_path()
        try:
            text = target.read_text(encoding="utf-8")
        except FileNotFoundError:
            if path is not None:
                msg = f"Settings file {target} does not exist"
                raise ConfigurationError(msg) from None
            return Settings(path=target)
        except OSError as err:
            msg = f"Cannot read {target}: {err}"
            raise ConfigurationError(msg) from err
        return cls.parse(text, target)

    @classmethod
    def parse(cls, text: str, path: Path | None = None) -> Settings:
        """Validate TOML ``text`` into settings.

        Raises:
            ConfigurationError: If the text is not valid TOML or a value is wrong.
        """
        where = str(path) if path is not None else "settings"
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as err:
            msg = f"{where} is not valid TOML: {err}"
            raise ConfigurationError(msg) from err
        cls._check_keys(data, where)
        routing = cls._table(data, "routing", where)
        ui = cls._table(data, "ui", where)
        broker = cls._table(data, "broker", where)
        bridge = cls._table(data, "bridge", where)
        unknown = cls._choice(
            routing, "unknown", [p.value for p in UnknownRoutePolicy], "user", where
        )
        theme = cls._choice(ui, "theme", list(THEMES), "dark", where)
        sources = broker.get("sources", ["winget"])
        if not isinstance(sources, list) or not all(
            isinstance(s, str) and s.strip() for s in sources
        ):
            msg = f"{where}: broker.sources must be a list of source names"
            raise ConfigurationError(msg)
        module_path = bridge.get("module_path")
        if module_path is not None and not isinstance(module_path, str):
            msg = f"{where}: bridge.module_path must be a string"
            raise ConfigurationError(msg)
        return Settings(
            unknown_route=UnknownRoutePolicy(unknown),
            theme=theme,
            broker_sources=tuple(s.strip().lower() for s in sources),
            module_path=module_path,
            path=path,
        )

    @staticmethod
    def _check_keys(data: dict[str, object], where: str) -> None:
        """Reject unknown tables and keys so typos do not pass silently."""
        for table, value in data.items():
            if table not in KNOWN:
                msg = f"{where}: unknown table [{table}]"
                raise ConfigurationError(msg)
            if not isinstance(value, dict):
                msg = f"{where}: [{table}] must be a table"
                raise ConfigurationError(msg)
            for key in value:
                if key not in KNOWN[table]:
                    msg = f"{where}: unknown key {table}.{key}"
                    raise ConfigurationError(msg)

    @staticmethod
    def _table(data: dict[str, object], name: str, where: str) -> dict[str, object]:
        """Return a table, empty when absent."""
        value = data.get(name, {})
        if not isinstance(value, dict):
            msg = f"{where}: [{name}] must be a table"
            raise ConfigurationError(msg)
        return {str(k): v for k, v in value.items()}

    @staticmethod
    def _choice(
        table: dict[str, object], key: str, allowed: list[str], default: str, where: str
    ) -> str:
        """Return a string value that must be one of ``allowed``."""
        value = table.get(key, default)
        if not isinstance(value, str) or value not in allowed:
            msg = f"{where}: {key} must be one of {', '.join(allowed)}"
            raise ConfigurationError(msg)
        return value
