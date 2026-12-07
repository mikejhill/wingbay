"""Pins: what kinds WinGet supports, and the rules a pin request must meet."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from wingbay.exceptions import PinError
from wingbay.models import Package

ID_PATTERN: Final = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9.+_-]{0,127}\Z")
# A version range for a gating pin: a version whose last part may be ``*``.
RANGE_PATTERN: Final = re.compile(r"\A(?:[A-Za-z0-9][A-Za-z0-9.+_-]{0,62}\*?|\*)\Z")
SOURCE_PATTERN: Final = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


class PinKind(StrEnum):
    """The three pins ``winget pin add`` makes."""

    PINNING = "pinning"
    BLOCKING = "blocking"
    GATING = "gating"

    @property
    def label(self) -> str:
        """The name shown in lists."""
        return self.value.capitalize()

    @property
    def meaning(self) -> str:
        """What the pin does, in one line."""
        return {
            PinKind.PINNING: "Left out of 'upgrade all'; an explicit upgrade still works.",
            PinKind.BLOCKING: "Never upgraded, not even explicitly, until unpinned.",
            PinKind.GATING: "Upgraded only within a version range, such as 1.2.*.",
        }[self]


@dataclass(frozen=True, slots=True)
class Pin:
    """One pin as WinGet stores it."""

    package_id: str
    kind: PinKind
    # The source name (``winget``, ``msstore``), or None for an installed-only pin.
    source: str | None = None
    # The gated range, or the pinned version; empty when there is none.
    version: str = ""


@dataclass(frozen=True, slots=True)
class PinOutcome:
    """What happened to one pin request."""

    package_id: str
    ok: bool
    message: str = ""


class PinRules:
    """Validate a pin request before any command is built."""

    @staticmethod
    def check(package: Package, kind: PinKind, version: str | None) -> str | None:
        """Return the validated range for ``kind``, or None when it takes none.

        Raises:
            PinError: If the id, source, or range is not safe to pass on.
        """
        PinRules.check_package(package.id, package.source)
        if kind is PinKind.GATING:
            text = (version or "").strip()
            if not RANGE_PATTERN.match(text):
                msg = (
                    f"'{text}' is not a version range. Use a version, optionally ending in *, "
                    "such as 1.2.* or 4.0.1."
                )
                raise PinError(msg)
            return text
        if version is not None and version.strip():
            msg = f"A {kind} pin takes no version"
            raise PinError(msg)
        return None

    @staticmethod
    def check_package(package_id: str, source: str | None) -> None:
        """Reject ids and sources that are not plain words.

        Raises:
            PinError: If either is unsafe.
        """
        if not ID_PATTERN.match(package_id):
            msg = f"'{package_id}' is not a package id WinGBay can pin"
            raise PinError(msg)
        if source is not None and not SOURCE_PATTERN.match(source):
            msg = f"'{source}' is not a source name WinGBay can pass on"
            raise PinError(msg)
