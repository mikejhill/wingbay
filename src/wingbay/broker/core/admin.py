"""Installing and removing the broker, as the interfaces see it."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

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
