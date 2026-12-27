"""Exception hierarchy for Wingbay."""

from __future__ import annotations

from wingbay.shared import AppError


class ConfigurationError(AppError):
    """The configuration file or a setting is invalid."""


class ConfirmationRequiredError(AppError):
    """A destructive or unattended run was not confirmed."""
