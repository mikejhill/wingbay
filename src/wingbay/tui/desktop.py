"""Desktop helpers for the TUI: the clipboard, folders, and files in them."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol, cast

if TYPE_CHECKING:
    from textual.app import App

logger = logging.getLogger(__name__)

CLIP_TIMEOUT: Final = 5


class DesktopHost(Protocol):
    """An app that carries a Desktop; screens use it without importing the app."""

    desktop: Desktop


def desktop_of(app: object) -> Desktop:
    """Return the Desktop an app carries, without importing the app's module."""
    return cast("DesktopHost", app).desktop


class Desktop:
    """Copy text, open folders, and show files on the user's desktop.

    Copying uses the terminal's clipboard escape (OSC 52) and, on Windows,
    ``clip.exe`` as well, because not every terminal honours OSC 52.
    """

    def copy(self, app: App[object], text: str) -> None:
        """Put ``text`` on the clipboard."""
        app.copy_to_clipboard(text)
        if sys.platform != "win32":
            return
        clip = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "clip.exe"
        try:
            subprocess.run(  # noqa: S603 - fixed executable, text on stdin
                [str(clip)],
                input=("\ufeff" + text).encode("utf-16-le"),
                check=True,
                timeout=CLIP_TIMEOUT,
                capture_output=True,
            )
        except (OSError, subprocess.SubprocessError) as err:
            logger.debug("clip.exe failed: %s", err)

    def open_folder(self, folder: str) -> bool:
        """Open ``folder`` in the file manager; return False when it cannot."""
        path = Path(folder)
        if not path.is_dir():
            return False
        if sys.platform == "win32":
            os.startfile(path)  # noqa: S606 - opens a folder Wingbay created
            return True
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        try:
            subprocess.Popen([opener, str(path)])  # noqa: S603 - fixed opener
        except OSError:
            return False
        return True

    def reveal(self, path: str) -> bool:
        """Show a file selected in its folder, or open a folder; return False when it cannot."""
        target = Path(path)
        if not target.is_file():
            return self.open_folder(path)
        if sys.platform == "win32":
            explorer = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "explorer.exe"
            # Explorer reads its own quoting, which a list of arguments would change.
            command: str | list[str] = f'"{explorer}" /select,"{target}"'
        elif sys.platform == "darwin":
            command = ["open", "-R", str(target)]
        else:
            return self.open_folder(str(target.parent))
        try:
            subprocess.Popen(command)  # noqa: S603 - fixed program, a path Wingbay wrote
        except OSError:
            return False
        return True
