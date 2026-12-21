"""User settings from the per-user config.toml; every key is optional."""

from __future__ import annotations

import json
import os
import re
import tempfile
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final

from wingbay.core.router import UnknownRoutePolicy
from wingbay.exceptions import ConfigurationError
from wingbay.paths import AppPaths

THEMES: Final = ("dark", "light", "black")
DEFAULT_THEME: Final = "dark"
# The Type filters of the package grid, in its order.
TYPES: Final = ("installed", "upgrades", "pinned", "available", "all")
DEFAULT_TYPE: Final = "installed"
KNOWN: Final = {
    "routing": {"unknown"},
    "ui": {"theme", "default_type"},
    "broker": {"sources"},
    "bridge": {"module_path"},
    "history": {"keep"},
}
EXAMPLE: Final = """\
# WinGBay settings. Every key is optional.

[routing]
# Where items with no elevation data go: "user", "admin", or "ask".
unknown = "user"

[ui]
# "dark", "light", or "black" (pure black for OLED screens).
theme = "dark"
# The type the package list starts on: "installed", "upgrades", "pinned",
# "available", or "all".
default_type = "installed"

[broker]
# Sources the elevated broker may install from. The broker also enforces
# its own allowlist in %ProgramFiles%\\WinGBay\\allowlist.json.
sources = ["winget"]

[history]
# How many entries the history keeps; 0 keeps every one.
keep = 0

[bridge]
# Path of Microsoft.WinGet.Client.psd1; the newest installed copy when unset.
# module_path = "C:\\\\path\\\\to\\\\Microsoft.WinGet.Client.psd1"
"""


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated settings with defaults."""

    unknown_route: UnknownRoutePolicy = UnknownRoutePolicy.USER
    theme: str = DEFAULT_THEME
    default_type: str = DEFAULT_TYPE
    broker_sources: tuple[str, ...] = ("winget",)
    module_path: str | None = None
    # History entries to keep; 0 keeps every one.
    history_keep: int = 0
    path: Path | None = field(default=None, compare=False)
    # Problems that did not stop the load, for the user.
    warnings: tuple[str, ...] = ()


class SettingsLoader:
    """Find, read, and validate the settings file."""

    @staticmethod
    def default_path() -> Path:
        """The per-user settings file path (see ``wingbay.paths``)."""
        return AppPaths.resolve().config_file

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
        history = cls._table(data, "history", where)
        unknown = cls._choice(
            routing, "unknown", [p.value for p in UnknownRoutePolicy], "user", where
        )
        theme, bad_theme = cls._lenient(ui, "theme", THEMES, DEFAULT_THEME, where)
        kind, bad_type = cls._lenient(ui, "default_type", TYPES, DEFAULT_TYPE, where)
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
        keep = history.get("keep", 0)
        if isinstance(keep, bool) or not isinstance(keep, int) or keep < 0:
            msg = f"{where}: history.keep must be a whole number, 0 or more"
            raise ConfigurationError(msg)
        return Settings(
            unknown_route=UnknownRoutePolicy(unknown),
            theme=theme,
            default_type=kind,
            broker_sources=tuple(s.strip().lower() for s in sources),
            module_path=module_path,
            history_keep=keep,
            path=path,
            warnings=bad_theme + bad_type,
        )

    @classmethod
    def _lenient(
        cls, table: dict[str, object], key: str, allowed: Sequence[str], default: str, where: str
    ) -> tuple[str, tuple[str, ...]]:
        """The value, or the default and a warning: a wrong preference never stops the app."""
        try:
            return cls._choice(table, key, list(allowed), default, where), ()
        except ConfigurationError as err:
            return default, (f"{err}; using {default}",)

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


class UiWriter:
    """Save one ``[ui]`` preference, leaving every other line as the user wrote it."""

    _HEADER: Final = re.compile(r"\s*\[")
    _UI: Final = re.compile(r"\s*\[\s*ui\s*\]")
    _VALUE: Final = r"""\s*=\s*)("[^"]*"|'[^']*'|[^\s#]+)"""

    @classmethod
    def save(cls, key: str, value: str, path: Path) -> None:
        """Write ``ui.<key>`` to ``path``, creating the file when there is none.

        Raises:
            ConfigurationError: If the file is not valid settings, cannot be
                changed safely, or cannot be written.
        """
        # Follow a link, such as one into a dotfiles repository, instead of replacing it.
        target = path.resolve()
        try:
            # Bytes, so the line endings stay as they are.
            text = target.read_bytes().decode("utf-8") if target.exists() else ""
            updated = cls.updated(text, key, value, path)
            if updated != text:
                cls._replace(target, updated)
        except (OSError, UnicodeDecodeError) as err:
            msg = f"Cannot save ui.{key} in {path}: {err}"
            raise ConfigurationError(msg) from err

    @classmethod
    def updated(cls, text: str, key: str, value: str, path: Path | None = None) -> str:
        """``text`` with ``ui.<key>`` set to ``value`` and nothing else changed.

        Raises:
            ConfigurationError: If ``text`` is not valid settings, or sets the
                key in a form this cannot edit.
        """
        before = SettingsLoader.parse(text, path)
        newline = "\r\n" if "\r\n" in text else "\n"
        setting = f'{key} = "{value}"{newline}'
        lines = text.splitlines(keepends=True)
        header = next((i for i, line in enumerate(lines) if cls._UI.match(line)), None)
        if header is None:
            gap = "" if not text else newline if text.endswith("\n") else newline * 2
            result = f"{text}{gap}[ui]{newline}{setting}"
        else:
            if not lines[header].endswith("\n"):
                lines[header] += newline
            cls._set(lines, header + 1, key, value, setting)
            result = "".join(lines)
        # The edit works on lines, so check what it means before anything is written.
        ui = {"theme": before.theme, "default_type": before.default_type, key: value}
        expected = replace(before, **ui, warnings=())
        try:
            safe = replace(SettingsLoader.parse(result, path), warnings=()) == expected
        except ConfigurationError:
            safe = False
        if not safe:
            msg = f"Cannot edit ui.{key} in {path or 'settings'}; set it there yourself"
            raise ConfigurationError(msg)
        return result

    @classmethod
    def _set(cls, lines: list[str], start: int, key: str, value: str, setting: str) -> None:
        """Change the key's line in the table whose keys begin at ``start``, or add one."""
        pattern = re.compile(rf"(\s*{key}{cls._VALUE}")
        for index in range(start, len(lines)):
            if cls._HEADER.match(lines[index]):
                break
            if (found := pattern.match(lines[index])) is not None:
                lines[index] = f'{found[1]}"{value}"{lines[index][found.end() :]}'
                return
        lines.insert(start, setting)

    @staticmethod
    def _replace(target: Path, text: str) -> None:
        """Write ``target`` in one step, so a crash leaves the old or the new file."""
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=target.parent, prefix=f"{target.name}.")
        draft = Path(name)
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(text.encode("utf-8"))
            draft.replace(target)
        finally:
            draft.unlink(missing_ok=True)


class AcknowledgementFile:
    """Acknowledgements adapter: a small JSON file next to the settings file.

    It only decides whether WinGBay warns again. The broker never reads it,
    and nothing that runs elevated trusts it (ADR-0018).
    """

    KEY: Final = "winget_settings"

    def __init__(self, path: Path) -> None:
        self.path = path

    def acknowledged(self) -> frozenset[str]:
        """Names in the file; empty when it is missing, unreadable, or not the expected shape."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return frozenset()
        names = data.get(self.KEY) if isinstance(data, dict) else None
        if not isinstance(names, list):
            return frozenset()
        return frozenset(name for name in names if isinstance(name, str))

    def acknowledge(self, names: Iterable[str]) -> None:
        """Add ``names`` and write the file in one step.

        Raises:
            OSError: If the file cannot be written.
        """
        merged = sorted(self.acknowledged() | set(names))
        text = json.dumps({self.KEY: merged}, indent=2) + "\n"
        UiWriter._replace(self.path.resolve(), text)
