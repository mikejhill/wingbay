"""Ports the core needs from the outside world: catalog, runner, broker, clock."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from wingbay.runs import BrokerState


@dataclass(frozen=True, slots=True)
class BrokerAdmin:
    """Broker install, status, and removal, supplied by the composition root.

    Install and removal each show one UAC prompt and raise ``BrokerError``
    when it is declined or the step fails.
    """

    state: Callable[[], BrokerState]
    install: Callable[[], None]
    uninstall: Callable[[], None]


class Terminal(Protocol):
    """Where a command prints its lines and asks its questions."""

    def say(self, text: str, *, error: bool = False) -> None:
        """Print one line, on stderr when ``error``."""

    def ask(self, question: str) -> bool | None:
        """Ask a yes/no question that Enter answers with yes; None without a terminal."""
