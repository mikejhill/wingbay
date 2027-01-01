r"""Where Wingbay keeps its files: XDG-style folders in the user profile.

Settings live in ``%XDG_CONFIG_HOME%\wingbay`` (default ``~\.config\wingbay``)
and logs in ``%XDG_STATE_HOME%\wingbay`` (default ``~\.local\state\wingbay``).
The optional broker keeps its own files under Program Files and ProgramData.
"""

from __future__ import annotations

import logging
import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

logger = logging.getLogger(__name__)

APP_NAME: Final = "wingbay"
LEGACY_FOLDER: Final = "Wingbay"
CONFIG_NAME: Final = "config.toml"
ACKNOWLEDGED_NAME: Final = "acknowledged.json"
HISTORY_NAME: Final = "history.jsonl"
LOGS_FOLDER: Final = "logs"


@dataclass(frozen=True, slots=True)
class AppPaths:
    """The per-user folders Wingbay reads and writes."""

    config_dir: Path
    state_dir: Path
    legacy_config: Path | None = None

    @classmethod
    def resolve(cls, env: Mapping[str, str] | None = None, home: Path | None = None) -> AppPaths:
        """Return the paths for ``env`` (default: the process environment).

        XDG variables that hold a relative path are ignored, as the XDG base
        directory specification requires.
        """
        environ = os.environ if env is None else env
        profile = home or Path.home()
        config_home = cls._base(environ.get("XDG_CONFIG_HOME"), profile / ".config")
        state_home = cls._base(environ.get("XDG_STATE_HOME"), profile / ".local" / "state")
        appdata = environ.get("APPDATA")
        legacy = Path(appdata) / LEGACY_FOLDER / CONFIG_NAME if appdata not in {None, ""} else None
        return cls(config_home / APP_NAME, state_home / APP_NAME, legacy)

    @property
    def config_file(self) -> Path:
        """The settings file."""
        return self.config_dir / CONFIG_NAME

    @property
    def acknowledged_file(self) -> Path:
        """The risky WinGet settings the user accepted (ADR-0018)."""
        return self.config_dir / ACKNOWLEDGED_NAME

    @property
    def history_file(self) -> Path:
        """Every step Wingbay ran, one JSON object per line (ADR-0019)."""
        return self.state_dir / HISTORY_NAME

    @property
    def logs_dir(self) -> Path:
        """Run logs and the app's own log."""
        return self.state_dir / LOGS_FOLDER

    def migrate_legacy(self) -> str | None:
        r"""Move a settings file from the old ``%APPDATA%\Wingbay`` folder, once.

        Returns:
            A message for the user when the file moved or could not move,
            otherwise None.
        """
        legacy = self.legacy_config
        if legacy is None or not legacy.is_file() or self.config_file.exists():
            return None
        try:
            self.config_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(legacy, self.config_file)
        except OSError as err:
            logger.warning("Settings migration failed: %s", err)
            return f"Could not move settings from {legacy} to {self.config_file}: {err}"
        try:
            legacy.parent.rmdir()
        except OSError:
            logger.debug("Left %s in place: not empty", legacy.parent)
        return f"Moved settings from {legacy} to {self.config_file}."

    @staticmethod
    def _base(value: str | None, default: Path) -> Path:
        """Return an absolute XDG base folder, or ``default``."""
        if value is not None and value != "" and Path(value).is_absolute():
            return Path(value)
        return default
