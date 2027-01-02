"""Errors raised while a plan runs."""

from __future__ import annotations

from wingbay.shared import AppError


class BrokerError(AppError):
    """The elevated broker could not be installed, launched, or trusted."""


class BrokerLostError(BrokerError):
    """The broker went away during a run.

    ``started`` is False when the item had not started: nothing ran, so it can
    run again. When True the item may have run, and it is never run again.
    """

    def __init__(self, message: str, *, started: bool) -> None:
        super().__init__(message)
        self.started = started


class ReadsStoppedError(AppError):
    """Wingbay is closing, so no more reads start."""


class RunDeclinedError(AppError):
    """The user went back instead of running without the broker; nothing ran."""
