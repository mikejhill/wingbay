"""Fail unless every header in a source archive is in the POSIX (pax) tar format.

PyPI will stop accepting source archives with GNU-style tar headers.

Usage:
    python scripts/check_sdist.py dist/wingbay-1.2.3.tar.gz
"""

from __future__ import annotations

import gzip
import sys
from pathlib import Path
from typing import Final

BLOCK: Final = 512
# The magic and version fields of a POSIX header; GNU tar writes b"ustar  \0".
POSIX: Final = b"ustar\x0000"
# GNU extensions: long name, long link name, and sparse file.
GNU_TYPES: Final = b"LKS"


class SdistFormat:
    """Read the raw tar headers; ``tarfile`` accepts every format without saying which."""

    @staticmethod
    def problems(archive: bytes) -> list[str]:
        """Entries of the uncompressed ``archive`` that are not POSIX; empty when all are."""
        found: list[str] = []
        offset = 0
        entries = 0
        while any(header := archive[offset : offset + BLOCK]):
            entries += 1
            name = header[:100].rstrip(b"\0").decode("utf-8", errors="replace")
            kind = header[156:157]
            if header[257:265] != POSIX or kind in GNU_TYPES:
                found.append(f"{name}: magic {header[257:265]!r}, type {kind!r}")
            size = int(header[124:136].strip(b"\0 ") or b"0", 8)
            offset += BLOCK + (size + BLOCK - 1) // BLOCK * BLOCK
        return found if entries else ["the archive has no entries"]

    @classmethod
    def main(cls, paths: list[str]) -> int:
        """Check each archive named on the command line."""
        if not paths:
            print("usage: check_sdist.py ARCHIVE...", file=sys.stderr)
            return 2
        failed = False
        for path in map(Path, paths):
            found = cls.problems(gzip.decompress(path.read_bytes()))
            failed = failed or bool(found)
            for problem in found:
                print(f"{path.name}: not a pax archive: {problem}", file=sys.stderr)
            if not found:
                print(f"{path.name}: every header is in the pax format")
        return int(failed)


if __name__ == "__main__":
    sys.exit(SdistFormat.main(sys.argv[1:]))
