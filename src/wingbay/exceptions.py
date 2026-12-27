"""Exception hierarchy for Wingbay."""

from __future__ import annotations

from wingbay.runs import BrokerError
from wingbay.shared import AppError


class ConfigurationError(AppError):
    """The configuration file or a setting is invalid."""


class ProtocolError(BrokerError):
    """A broker message or plan broke the protocol rules."""


class ConfirmationRequiredError(AppError):
    """A destructive or unattended run was not confirmed."""
