"""Rules about the package layout that import-linter cannot express."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

import wingbay

ROOT = Path(wingbay.__file__).parent
# Adapter modules of features too small to have an ``adapters`` package.
FLAT_ADAPTERS = {
    "wingbay.history.history_file",
    "wingbay.pins.winget_pins",
    "wingbay.risks.acknowledgement_file",
    "wingbay.risks.winget_settings",
}
DELIVERY = [ROOT / "cli.py", *sorted((ROOT / "tui").rglob("*.py"))]


class Surface:
    """Where the names a module imports from a feature's package are defined."""

    @staticmethod
    def adapters(path: Path) -> list[str]:
        """The adapter names ``path`` imports, as ``feature.Name``."""
        found = []
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ImportFrom) or not (node.module or "").startswith(
                "wingbay."
            ):
                continue
            package = importlib.import_module(node.module or "")
            for name in (alias.name for alias in node.names):
                home = getattr(getattr(package, name), "__module__", "")
                if ".adapters." in home or home in FLAT_ADAPTERS:
                    found.append(f"{node.module}.{name}")
        return found


def test_composition_root_adapters_are_recognized() -> None:
    assert "wingbay.runs.WingetRunner" in Surface.adapters(ROOT / "__main__.py")
    assert "wingbay.pins.WingetPins" in Surface.adapters(ROOT / "__main__.py")


@pytest.mark.parametrize("path", DELIVERY, ids=lambda path: path.stem)
def test_interfaces_never_use_an_adapter(path: Path) -> None:
    assert Surface.adapters(path) == []
