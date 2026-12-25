"""A small sentence case checker for placeholders, prompts, and progress."""

from __future__ import annotations

import re
from typing import Final

from tests.support.title_case import EDGES, NAMES, SKIP

# Key names keep their capital inside a sentence.
KEYS: Final = frozenset({"Ctrl+C", "Enter", "Escape", "Tab", "CLI"})
# Each sentence starts with a capital of its own.
STARTS: Final = re.compile(r"[.!?]\s+")


class SentenceCase:
    """Check that text starts with a capital and then capitalizes only names."""

    @classmethod
    def problems(cls, text: str) -> list[str]:
        """Words in ``text`` that break sentence case; empty when it is fine."""
        found: list[str] = []
        for sentence in STARTS.split(text):
            words = SKIP.sub("{}", sentence).split()
            for index, raw in enumerate(words):
                word = raw.strip(EDGES + ":").removesuffix("'s")
                if not word or "{" in word or word in NAMES | KEYS:
                    continue
                if word[0].isupper() != (index == 0):
                    found.append(word)
        return found
