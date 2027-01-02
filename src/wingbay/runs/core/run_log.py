"""The line format of a run log: each item's lines carry its number and name (ADR-0045)."""

from __future__ import annotations

import re
from typing import Final

from wingbay.shared import DisplayText

# Logs from older versions carry only the number, ``[2]``.
ITEM_LINE: Final = re.compile(
    r"^(?P<time>\d\d:\d\d:\d\d )\[(?P<seq>\d+)(?: [^\]]*)?\] (?P<text>.*)$"
)
# A bracket in a name would end the mark early.
BRACKETS: Final = str.maketrans("[]", "()")
NAME_LIMIT: Final = 40


class RunLog:
    """Mark an item's lines in a run log, and pick them out again."""

    @staticmethod
    def name(title: str) -> str:
        """A package's name as a mark shows it: one line, short, and without brackets."""
        return DisplayText.cell(title, limit=NAME_LIMIT).translate(BRACKETS)

    @classmethod
    def mark(cls, seq: int, title: str, text: str) -> list[str]:
        """``text`` as lines that each start with the mark of item ``seq``."""
        mark = f"[{f'{seq} {cls.name(title)}'.rstrip()}]"
        return [f"{mark} {line}" for line in text.splitlines()]

    @staticmethod
    def item_lines(text: str, seq: int) -> list[str]:
        """Item ``seq``'s lines of the run log ``text``, with their times but without the mark."""
        found = (ITEM_LINE.match(line) for line in text.splitlines())
        return [f"{m['time']}{m['text']}" for m in found if m is not None and int(m["seq"]) == seq]
