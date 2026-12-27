"""Make text from packages, manifests, and WinGet safe to show."""

from __future__ import annotations

import re
from typing import Final

# Escape sequences first, so their parameters go too; tab and newline survive.
CONTROL_CHARACTERS: Final = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"  # CSI sequences
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC sequences
    r"|[\x00-\x08\x0b-\x1f\x7f-\x9f]"  # other C0 and C1 controls
    r"|[\u200e\u200f\u202a-\u202e\u2066-\u2069]"  # bidi overrides that reorder text
)

WHITESPACE_RUNS: Final = re.compile(r"\s+")


class DisplayText:
    """Sanitize text from installers and catalogs before it reaches a terminal."""

    @staticmethod
    def clean(text: str, *, limit: int = 2000) -> str:
        """Strip control characters and escape sequences, then cap the length."""
        cleaned = CONTROL_CHARACTERS.sub("", text)
        return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"

    @classmethod
    def cell(cls, text: str | None, *, limit: int = 200) -> str:
        """Clean ``text`` for one table cell: one line, runs of whitespace collapsed."""
        if text is None:
            return ""
        return cls.clean(WHITESPACE_RUNS.sub(" ", text).strip(), limit=limit)
