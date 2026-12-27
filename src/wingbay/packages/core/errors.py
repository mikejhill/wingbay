"""Errors raised when packages cannot be read."""

from __future__ import annotations

from wingbay.shared import AppError


class CatalogError(AppError):
    """The WinGet catalog could not be read."""


class BridgeError(CatalogError):
    """The PowerShell catalog bridge failed, timed out, or broke its protocol."""
