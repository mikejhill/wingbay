"""The line format of a run log: each item's lines carry its number (ADR-0037)."""

from __future__ import annotations

import re
from typing import Final

ITEM_LINE: Final = re.compile(r"^(?P<time>\d\d:\d\d:\d\d )\[(?P<seq>\d+)\] (?P<text>.*)$")


class RunLog:
    """Mark an item's lines in a run log, and pick them out again."""

    @staticmethod
    def mark(seq: int, text: str) -> list[str]:
        """``text`` as lines that each start with the mark of item ``seq``."""
        return [f"[{seq}] {line}" for line in text.splitlines()]

    @staticmethod
    def item_lines(text: str, seq: int) -> list[str]:
        """Item ``seq``'s lines of the run log ``text``, with their times but without the mark."""
        found = (ITEM_LINE.match(line) for line in text.splitlines())
        return [f"{m['time']}{m['text']}" for m in found if m is not None and int(m["seq"]) == seq]
