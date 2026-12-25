"""The preferences the Settings page shows and changes, kept apart so the app needs no screen."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from wingbay.config import DEFAULT_LOGS_KEEP, DEFAULT_THEME, DEFAULT_TYPE, Settings
from wingbay.core.router import UnknownRoutePolicy


@dataclass(slots=True)
class Preferences:
    """The settings the Settings page shows and changes, as they are now."""

    theme: str = DEFAULT_THEME
    default_type: str = DEFAULT_TYPE
    unknown_route: str = UnknownRoutePolicy.USER.value
    history_keep: int = 0
    logs_keep: int = DEFAULT_LOGS_KEEP
    sources: tuple[str, ...] = ("winget",)
    # Wingbay's files and folders, by what they are.
    files: tuple[tuple[str, Path], ...] = field(default_factory=tuple[tuple[str, Path], ...])

    @classmethod
    def of(cls, settings: Settings, files: tuple[tuple[str, Path], ...] = ()) -> Preferences:
        """The preferences ``settings`` loaded."""
        return cls(
            theme=settings.theme,
            default_type=settings.default_type,
            unknown_route=settings.unknown_route.value,
            history_keep=settings.history_keep,
            logs_keep=settings.logs_keep,
            sources=settings.broker_sources,
            files=files,
        )
