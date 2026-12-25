"""The package spells its name one way (ADR-0026)."""

from __future__ import annotations

from pathlib import Path

import wingbay

OLD_SPELLING = b"WinGBay"


def test_package_never_uses_the_old_spelling() -> None:
    package = Path(wingbay.__file__).parent
    files = [p for p in package.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    assert any(p.name == "install-broker.ps1" for p in files)
    assert [p.name for p in files if OLD_SPELLING in p.read_bytes()] == []
