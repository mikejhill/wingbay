"""Decode what console programs print."""

from __future__ import annotations

import locale
from typing import Final


class OutputDecoder:
    """Decode winget's console bytes: UTF-8 when valid, else the ANSI code page."""

    FALLBACK: Final = locale.getencoding()

    @classmethod
    def decode(cls, data: bytes) -> str:
        """Return ``data`` as text without ever raising."""
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode(cls.FALLBACK, errors="replace")
