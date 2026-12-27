"""The file that remembers which risky settings the user accepted."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from wingbay.shared import AtomicFile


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
        AtomicFile.replace(self.path.resolve(), text)

    def clear(self) -> None:
        """Forget every acknowledgement, so Wingbay warns again.

        Raises:
            OSError: If the file exists and cannot be removed.
        """
        self.path.resolve().unlink(missing_ok=True)
