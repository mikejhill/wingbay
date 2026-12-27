"""Ports the core needs from the outside world: catalog, runner, broker, clock."""

from __future__ import annotations

from typing import Protocol


class Terminal(Protocol):
    """Where a command prints its lines and asks its questions."""

    def say(self, text: str, *, error: bool = False) -> None:
        """Print one line, on stderr when ``error``."""

    def ask(self, question: str) -> bool | None:
        """Ask a yes/no question that Enter answers with yes; None without a terminal."""
