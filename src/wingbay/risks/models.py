"""WinGet settings that weaken WinGet's own checks."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RiskySetting:
    """A WinGet setting or policy that lets a WinGet flag skip a safety check.

    Wingbay and its broker never pass the flag, so the setting does not change
    what Wingbay runs; the user still hears about it once before a run.
    """

    # The setting or policy name, such as "LocalManifestFiles"; also the acknowledgement key.
    name: str
    # The flag it allows, such as "--manifest".
    flag: str
    # Part of a sentence: what the flag lets WinGet do.
    allows: str
    # A full sentence, which may hold a command on its own line.
    fix: str
