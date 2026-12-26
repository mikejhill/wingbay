"""A synthetic uv tool install."""

from __future__ import annotations

from typing import TYPE_CHECKING

from wingbay.backend.install import Install

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

LAUNCHER = b"MZ synthetic launcher"


class ToolDir:
    """A synthetic uv tool install: the tool folder, its receipt, and uv's bin folder."""

    def __init__(self, root: Path, names: Sequence[str] = ("wgb", "wingbay")) -> None:
        self.prefix = root / "tools" / "wingbay"
        self.bin = root / "bin"
        scripts = self.prefix / "Scripts"
        scripts.mkdir(parents=True)
        self.bin.mkdir()
        entries = []
        for name in names:
            (scripts / f"{name}.exe").write_bytes(LAUNCHER)
            (self.bin / f"{name}.exe").write_bytes(LAUNCHER)
            path = (self.bin / f"{name}.exe").as_posix()
            entries.append(f'    {{ name = "{name}", install-path = "{path}", from = "wingbay" }},')
        receipt = "\n".join(
            ["[tool]", 'requirements = [{ name = "wingbay" }]', "entrypoints = [", *entries, "]"]
        )
        (self.prefix / "uv-receipt.toml").write_text(receipt + "\n", encoding="utf-8")
        self.install = Install(self.prefix, self.prefix / "Lib" / "site-packages" / "wingbay")
