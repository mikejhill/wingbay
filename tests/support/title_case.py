"""A small Title Case checker for labels, headings, and key descriptions."""

from __future__ import annotations

import re
from typing import Final

# Articles, conjunctions, and short prepositions: lowercase unless first or last.
MINOR: Final = frozenset({"a", "an", "the", "and", "but", "or", "nor", "so", "yet", "as", "at",
                         "by", "for", "from", "in", "into", "of", "off", "on", "onto", "per",
                         "to", "up", "via", "vs", "with"})  # fmt: skip
# Product names and acronyms keep their own spelling.
NAMES: Final = frozenset(
    {"WinGet", "Wingbay", "UAC", "PowerShell", "ID", "Windows", "MIT", "Microsoft", "PC"}
)
# Format fields and quoted commands are not words of the label.
SKIP: Final = re.compile(r"\{[^}]*\}|'[^']*'|\"[^\"]*\"|“[^”]*”")
# A colon or a middle dot starts a new part, whose first word is capitalized.
PARTS: Final = re.compile(r"[:·]")
EDGES: Final = "()[],.;?!…/"


class TitleCase:
    """Check that a label is Title Case: every word capitalized except minor words inside."""

    @classmethod
    def problems(cls, label: str) -> list[str]:
        """Words in ``label`` that break Title Case; empty when it is fine."""
        found: list[str] = []
        text = SKIP.sub(" {} ", label)
        for part in PARTS.split(text):
            words = part.split()
            for index, raw in enumerate(words):
                word = raw.strip(EDGES)
                if not cls._checked(word):
                    continue
                edge = index in {0, len(words) - 1}
                if word.casefold() in MINOR and not edge:
                    if word != word.casefold():
                        found.append(word)
                elif not word[0].isupper():
                    found.append(word)
        return found

    @staticmethod
    def _checked(word: str) -> bool:
        """Whether ``word`` is an ordinary word: not a field, number, key, or name."""
        if not word or word == "{}" or word in NAMES:
            return False
        if any(ch.isdigit() for ch in word) or "." in word or "+" in word:
            return False
        if not any(ch.isalpha() for ch in word):
            return False
        # A single letter is a key name, such as the p in "p or Enter".
        return len(word) > 1
