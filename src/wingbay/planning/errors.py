"""Errors raised when a selection cannot become a plan."""

from __future__ import annotations

from wingbay.shared import AppError


class PlanError(AppError):
    """The selection cannot become a valid plan."""
