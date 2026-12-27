"""History adapter: JSON Lines in the XDG state folder (ADR-0019)."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, fields
from pathlib import Path
from typing import Final

from wingbay.history.entries import HistoryEntry

logger = logging.getLogger(__name__)

FORMAT: Final = 1
FIELDS: Final = frozenset(f.name for f in fields(HistoryEntry))


class HistoryFile:
    """HistoryStore adapter: one JSON object per line, appended, oldest first.

    ``keep`` caps the number of entries; 0 keeps every one. The file is plain
    text that the user may read, copy, or delete; Wingbay only adds to it, and
    trims it from the front when it passes the cap.
    """

    def __init__(self, path: Path, keep: int = 0) -> None:
        self.path = path
        self.keep = keep

    def append(self, entries: list[HistoryEntry]) -> None:
        """Add ``entries`` as lines, then trim to ``keep``.

        Raises:
            OSError: If the file cannot be written.
        """
        if not entries:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = "".join(self._line(entry) for entry in entries)
        with self.path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(lines)
        if self.keep > 0:
            self._trim()

    def entries(self) -> list[HistoryEntry]:
        """Every entry that parses, oldest first; a missing file has none."""
        try:
            text = self.path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return []
        except OSError as err:
            logger.warning("Cannot read the history: %s", err)
            return []
        found: list[HistoryEntry] = []
        for line in text.splitlines():
            entry = self._entry(line)
            if entry is not None:
                found.append(entry)
        return found

    @staticmethod
    def _line(entry: HistoryEntry) -> str:
        return json.dumps({"v": FORMAT, **asdict(entry)}, ensure_ascii=False) + "\n"

    @staticmethod
    def _entry(line: str) -> HistoryEntry | None:
        """One entry, or None for a blank, broken, or newer-format line."""
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict) or data.get("v") != FORMAT:
            return None
        values = {key: value for key, value in data.items() if key in FIELDS}
        try:
            return HistoryEntry(**values)
        except TypeError:
            return None

    def _trim(self) -> None:
        """Keep the newest ``keep`` lines, rewriting the file in one step."""
        lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        if len(lines) <= self.keep:
            return
        handle, name = tempfile.mkstemp(dir=self.path.parent, prefix=f"{self.path.name}.")
        draft = Path(name)
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as file:
                file.writelines(lines[-self.keep :])
            draft.replace(self.path)
        finally:
            draft.unlink(missing_ok=True)
