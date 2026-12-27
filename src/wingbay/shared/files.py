"""Write small files so a crash never leaves half of one."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


class AtomicFile:
    """Replace a file in one step."""

    @staticmethod
    def replace(target: Path, text: str) -> None:
        """Write ``target`` in one step, so a crash leaves the old or the new file."""
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=target.parent, prefix=f"{target.name}.")
        draft = Path(name)
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(text.encode("utf-8"))
            draft.replace(target)
        finally:
            draft.unlink(missing_ok=True)
