"""Exception hierarchy for WinGBay."""

from __future__ import annotations


class AppError(Exception):
    """Base class for all expected application errors."""


class ConfigurationError(AppError):
    """The configuration file or a setting is invalid."""


class PlanError(AppError):
    """The selection cannot become a valid plan."""


class CatalogError(AppError):
    """The WinGet catalog could not be read."""


class BridgeError(CatalogError):
    """The PowerShell catalog bridge failed, timed out, or broke its protocol."""


class BrokerError(AppError):
    """The elevated broker could not be installed, launched, or trusted."""


class RunDeclinedError(AppError):
    """The user went back instead of running without the broker; nothing ran."""


class ProtocolError(BrokerError):
    """A broker message or plan broke the protocol rules."""


class PinError(AppError):
    """A pin request is invalid, or WinGet's pins could not be read."""


class ConfirmationRequiredError(AppError):
    """A destructive or unattended run was not confirmed."""
