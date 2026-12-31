"""A stand-in for winget.exe: prints what winget prints and writes a log.

The mode comes from ``FAKE_WINGET_MODE``: ``ok`` installs, ``fail`` reports an
installer failure, ``slow`` stays silent long enough for a heartbeat,
and ``hang`` does not end by itself.
``winget pin`` succeeds without changing a pin, or reports no matching package in ``fail`` mode.

Like winget, it writes its diagnostic log as ``WinGet-<time>.log`` with its
command line in the header, into ``FAKE_WINGET_DIAG`` when that is set, and
an installer log to the ``--log`` path.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path


def main() -> int:
    """Behave like winget for the arguments given."""
    args = sys.argv[1:]
    mode = os.environ.get("FAKE_WINGET_MODE", "ok")
    log = args[args.index("--log") + 1] if "--log" in args else None
    out = sys.stdout.buffer

    def say(text: str, end: bytes = b"\r\n") -> None:
        out.write(text.encode("utf-8") + end)
        out.flush()

    if args[:1] == ["pin"]:
        say("   - ", end=b"\r")
        if mode == "fail":
            say("No installed package found matching input criteria.")
            return 0x8A150014 - 2**32
        say(f"Found Contoso Widget [{args[args.index('--id') + 1]}]")
        say("Pin added successfully" if args[1] == "add" else "Pin removed successfully")
        return 0
    say("Found Contoso Widget [Contoso.Widget] Version 2.0.0")
    say("   - ", end=b"\r")
    say("Downloading https://example.invalid/widget.zip")
    say("  ██████▒▒▒▒  1.00 MB / 2.00 MB", end=b"\r")
    say("  ██████████  2.00 MB / 2.00 MB")
    say("Successfully verified installer hash")
    diag = os.environ.get("FAKE_WINGET_DIAG")
    if diag is not None:
        name = f"WinGet-{time.strftime('%Y-%m-%d-%H-%M-%S')}.{os.getpid()}.log"
        with (Path(diag) / name).open("w", encoding="utf-8") as handle:
            handle.write("2026-01-01 00:00:00.000 <I> [CORE] Command line Args: winget.exe ")
            handle.write(" ".join(args) + "\n")
            handle.write("2026-01-01 00:00:00.000 <I> [CORE] Installer type: zip\n")
            handle.write("2026-01-01 00:00:00.001 <V> [CORE] noise\n")
    if log is not None:
        Path(log).write_text("installer: copied 3 files\n", encoding="utf-8")
    say("Starting package install...")
    if mode == "slow":
        time.sleep(0.6)
    if mode == "hang":
        time.sleep(60)
    if mode == "fail":
        say("Installer failed with exit code: 1603")
        return 0x8A150006 - 2**32
    say("Successfully installed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
