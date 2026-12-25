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
# How many runs keep their logs, and the most that can be kept.
DEFAULT_LOGS_KEEP: Final = 30
MAX_LOGS_KEEP: Final = 1000
KNOWN: Final = {
    "routing": {"unknown"},
    "ui": {"theme", "default_type"},
    "broker": {"sources"},
    "bridge": {"module_path"},
    "history": {"keep"},
    "logs": {"keep"},
}
EXAMPLE: Final = """\
# Wingbay settings. Every key is optional.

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

[logs]
# How many runs keep their log folders, 1 to 1000; older ones are deleted.
keep = 30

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
    # Runs whose log folders are kept.
    logs_keep: int = DEFAULT_LOGS_KEEP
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
        logs = cls._table(data, "logs", where)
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
        logs_keep = logs.get("keep", DEFAULT_LOGS_KEEP)
        if (
            isinstance(logs_keep, bool)
            or not isinstance(logs_keep, int)
            or not 1 <= logs_keep <= MAX_LOGS_KEEP
        ):
            msg = f"{where}: logs.keep must be a whole number from 1 to {MAX_LOGS_KEEP}"
            raise ConfigurationError(msg)
        return Settings(
            unknown_route=UnknownRoutePolicy(unknown),
            theme=theme,
            default_type=kind,
            broker_sources=tuple(s.strip().lower() for s in sources),
            module_path=module_path,
            history_keep=keep,
            logs_keep=logs_keep,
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


class SettingsWriter:
    """Save one setting, leaving every other line as the user wrote it.

    Comments, blank lines, line endings, and other keys stay. A file that is
    not valid settings is never changed: the save fails with the reason.
    """

    # The settings each table and key sets, so a save can check what it means.
    FIELDS: Final = {
        ("ui", "theme"): "theme",
        ("ui", "default_type"): "default_type",
        ("routing", "unknown"): "unknown_route",
        ("history", "keep"): "history_keep",
        ("logs", "keep"): "logs_keep",
    }
    _HEADER: Final = re.compile(r"\s*\[")
    _VALUE: Final = r"""\s*=\s*)("[^"]*"|'[^']*'|[^\s#]+)"""

    @classmethod
    def save(cls, table: str, key: str, value: str | int, path: Path) -> None:
        """Write ``<table>.<key>`` to ``path``, creating the file when there is none.

        Raises:
            ConfigurationError: If the file is not valid settings, cannot be
                changed safely, or cannot be written.
        """
        # Follow a link, such as one into a dotfiles repository, instead of replacing it.
        target = path.resolve()
        try:
            # Bytes, so the line endings stay as they are.
            text = target.read_bytes().decode("utf-8") if target.exists() else ""
            updated = cls.updated(text, table, key, value, path)
            if updated != text:
                cls.replace_file(target, updated)
        except (OSError, UnicodeDecodeError) as err:
            msg = f"Cannot save {table}.{key} in {path}: {err}"
            raise ConfigurationError(msg) from err

    @classmethod
    def updated(
        cls, text: str, table: str, key: str, value: str | int, path: Path | None = None
    ) -> str:
        """``text`` with ``<table>.<key>`` set to ``value`` and nothing else changed.

        Raises:
            ConfigurationError: If ``text`` is not valid settings, the key is not
                one this can save, or ``text`` sets it in a form this cannot edit.
        """
        name = cls.FIELDS.get((table, key))
        if name is None:
            msg = f"{table}.{key} cannot be saved from Wingbay"
            raise ConfigurationError(msg)
        before = SettingsLoader.parse(text, path)
        newline = "\r\n" if "\r\n" in text else "\n"
        literal = f'"{value}"' if isinstance(value, str) else str(value)
        setting = f"{key} = {literal}{newline}"
        lines = text.splitlines(keepends=True)
        heading = re.compile(rf"\s*\[\s*{re.escape(table)}\s*\]")
        header = next((i for i, line in enumerate(lines) if heading.match(line)), None)
        if header is None:
            gap = "" if not text else newline if text.endswith("\n") else newline * 2
            result = f"{text}{gap}[{table}]{newline}{setting}"
        else:
            if not lines[header].endswith("\n"):
                lines[header] += newline
            cls._set(lines, header + 1, key, literal, setting)
            result = "".join(lines)
        # The edit works on lines, so check what it means before anything is written.
        meant = UnknownRoutePolicy(value) if name == "unknown_route" else value
        expected = replace(before, **{name: meant}, warnings=())
        try:
            safe = replace(SettingsLoader.parse(result, path), warnings=()) == expected
        except (ConfigurationError, ValueError):
            safe = False
        if not safe:
            msg = f"Cannot edit {table}.{key} in {path or 'settings'}; set it there yourself"
            raise ConfigurationError(msg)
        return result

    @classmethod
    def _set(cls, lines: list[str], start: int, key: str, literal: str, setting: str) -> None:
        """Change the key's line in the table whose keys begin at ``start``, or add one."""
        pattern = re.compile(rf"(\s*{re.escape(key)}{cls._VALUE}")
        for index in range(start, len(lines)):
            if cls._HEADER.match(lines[index]):
                break
            if (found := pattern.match(lines[index])) is not None:
                lines[index] = f"{found[1]}{literal}{lines[index][found.end() :]}"
                return
        lines.insert(start, setting)

    @staticmethod
    def replace_file(target: Path, text: str) -> None:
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


class UiWriter:
    """Save one ``[ui]`` preference (see ``SettingsWriter``)."""

    @staticmethod
    def save(key: str, value: str, path: Path) -> None:
        """Write ``ui.<key>`` to ``path``.

        Raises:
            ConfigurationError: As ``SettingsWriter.save``.
        """
        SettingsWriter.save("ui", key, value, path)

    @staticmethod
    def updated(text: str, key: str, value: str, path: Path | None = None) -> str:
        """``text`` with ``ui.<key>`` set to ``value``.

        Raises:
            ConfigurationError: As ``SettingsWriter.updated``.
        """
        return SettingsWriter.updated(text, "ui", key, value, path)


class AcknowledgementFile:
    """Acknowledgements adapter: a small JSON file next to the settings file.

    It only decides whether Wingbay warns again. The broker never reads it,
    and nothing that runs elevated trusts it (ADR-0018).
    """

    KEY: Final = "accepted"
    # The key earlier versions wrote; still read.
    OLD_KEY: Final = "winget_settings"

    def __init__(self, path: Path) -> None:
        self.path = path

    def acknowledged(self) -> frozenset[str]:
        """Names in the file; empty when it is missing, unreadable, or not the expected shape."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return frozenset()
        if not isinstance(data, dict):
            return frozenset()
        found: set[str] = set()
        for key in (self.KEY, self.OLD_KEY):
            names = data.get(key)
            if isinstance(names, list):
                found.update(name for name in names if isinstance(name, str))
        return frozenset(found)

    def acknowledge(self, names: Iterable[str]) -> None:
        """Add ``names`` and write the file in one step.

        Raises:
            OSError: If the file cannot be written.
        """
        merged = sorted(self.acknowledged() | set(names))
        text = json.dumps({self.KEY: merged}, indent=2) + "\n"
        SettingsWriter.replace_file(self.path.resolve(), text)

    def clear(self) -> None:
        """Forget every acknowledgement, so Wingbay warns again.

        Raises:
            OSError: If the file exists and cannot be removed.
        """
        self.path.resolve().unlink(missing_ok=True)
