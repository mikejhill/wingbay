"""Write a command as one line a user can paste into PowerShell."""

from __future__ import annotations

import re
from typing import Final

# Words PowerShell and cmd both take without quotes.
PLAIN_WORD: Final = re.compile(r"^[A-Za-z0-9._+\-]+$")


class CommandLine:
    """Join and quote command arguments for PowerShell."""

    @classmethod
    def join(cls, args: list[str]) -> str:
        """Join arguments into one PowerShell line."""
        return " ".join(cls.quote(arg) for arg in args)

    @staticmethod
    def quote(arg: str) -> str:
        """Quote ``arg`` for PowerShell when it is not a plain word."""
        if PLAIN_WORD.fullmatch(arg):
            return arg
        return "'" + arg.replace("'", "''") + "'"
