"""PATH entries WinGet left behind after changing a portable package."""

from __future__ import annotations

import re
from typing import Final

from wingbay.runs.core.models import RunSummary
from wingbay.shared import DisplayText

REVIEW_PATH: Final = re.compile(r"^Review PATH for '(?P<folder>[^']+)'")
SHOWN: Final = 5
NOTE: Final = (
    "WinGet left these PATH entries because it could not tell who added them. "
    "Remove any you no longer need:"
)


class PathNotes:
    """Collect WinGet's PATH notes, which are easy to miss in the log."""

    @staticmethod
    def of(summary: RunSummary) -> str | None:
        """One warning that lists the folders, or None when WinGet named none."""
        folders = list(
            dict.fromkeys(
                DisplayText.cell(match["folder"], limit=300)
                for result in summary.results.values()
                for line in result.output.splitlines()
                if (match := REVIEW_PATH.match(line)) is not None
            )
        )
        if not folders:
            return None
        lines = [NOTE, *(f"  {folder}" for folder in folders[:SHOWN])]
        if len(folders) > SHOWN:
            lines.append(f"  and {len(folders) - SHOWN} more; see the run log")
        return "\n".join(lines)
