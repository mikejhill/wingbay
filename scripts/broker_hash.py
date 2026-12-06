"""Write or check src/wingbay/resources/broker.sha256.

Usage:
    uv run python scripts/broker_hash.py          # rewrite the pinned hash
    uv run python scripts/broker_hash.py --check  # fail if it is stale
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

RESOURCES = Path(__file__).resolve().parent.parent / "src" / "wingbay" / "resources"
SCRIPT = RESOURCES / "broker.ps1"
HASH_FILE = RESOURCES / "broker.sha256"


class BrokerHash:
    """Compute and pin the broker script hash."""

    @staticmethod
    def compute() -> str:
        """Return the SHA-256 of the broker script bytes."""
        return hashlib.sha256(SCRIPT.read_bytes()).hexdigest()

    @classmethod
    def main(cls) -> int:
        """Write the hash file, or check it with ``--check``."""
        parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
        parser.add_argument("--check", action="store_true", help="fail if the pinned hash is stale")
        args = parser.parse_args()
        actual = cls.compute()
        line = f"{actual}  broker.ps1\n"
        if args.check:
            pinned = HASH_FILE.read_text(encoding="ascii") if HASH_FILE.exists() else ""
            if pinned != line:
                print(
                    "broker.sha256 is stale: run 'uv run poe broker-hash'",
                    file=sys.stderr,
                )
                return 1
            return 0
        HASH_FILE.write_text(line, encoding="ascii", newline="\n")
        print(f"broker.sha256 = {actual}")
        return 0


if __name__ == "__main__":
    sys.exit(BrokerHash.main())
