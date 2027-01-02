"""The site an installer comes from, read from its address (ADR-0042)."""

from __future__ import annotations

from typing import ClassVar
from urllib.parse import urlsplit


class DownloadSite:
    """The part of an installer's address that says who controls the file."""

    # Hosts that serve anyone's files, and how many path parts name the owner there.
    SHARED_HOSTS: ClassVar[dict[str, int]] = {
        "bitbucket.org": 2,
        "codeberg.org": 2,
        "github.com": 2,
        "gitlab.com": 2,
        "raw.githubusercontent.com": 2,
        "sourceforge.net": 2,
        "storage.googleapis.com": 1,
    }

    @classmethod
    def of(cls, url: str) -> str | None:
        """The host ``url`` downloads from, with the owner on a shared host; None if unreadable.

        International names are shown encoded (``xn--``), so a look-alike letter
        cannot pass for the real one.
        """
        try:
            parts = urlsplit(url)
            host = (parts.hostname or "").encode("idna").decode("ascii").rstrip(".")
        except ValueError:
            return None
        if not host:
            return None
        owner = [part for part in parts.path.split("/") if part]
        return "/".join([host, *owner[: cls.SHARED_HOSTS.get(host.removeprefix("www."), 0)]])
