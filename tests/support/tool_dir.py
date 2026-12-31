"""A synthetic uv tool install."""

from __future__ import annotations

from typing import TYPE_CHECKING

from wingbay.self_upgrade import Install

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
        self.receipt = self.prefix / "uv-receipt.toml"
        self.install = Install(self.prefix, self.prefix / "Lib" / "site-packages" / "wingbay")

    def require(self, specifier: str) -> None:
        """Hold Wingbay to ``specifier``, as uv records it, beside another requirement."""
        text = self.receipt.read_text(encoding="utf-8")
        held = f'{{ name = "wingbay", specifier = "{specifier}" }}'
        other = '{ name = "contoso", specifier = "==1.0" }'
        text = text.replace('[{ name = "wingbay" }]', f"[\n    {held},\n    {other},\n]")
        self.receipt.write_text(text, encoding="utf-8")
