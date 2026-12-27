"""Errors raised by pin requests and WinGet's pin store."""

from __future__ import annotations

from wingbay.shared import AppError


class PinError(AppError):
    """A pin request is invalid, or WinGet's pins could not be read."""
