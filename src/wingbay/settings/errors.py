"""Errors raised by the settings file."""

from __future__ import annotations

from wingbay.shared import AppError


class ConfigurationError(AppError):
    """The configuration file or a setting is invalid."""
