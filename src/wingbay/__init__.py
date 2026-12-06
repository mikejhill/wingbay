"""WinGBay: keyboard-driven bulk WinGet installs, upgrades, and uninstalls."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

try:
    VERSION = version("wingbay")
except PackageNotFoundError:  # running from a source tree without metadata
    VERSION = "0.0.0+unknown"
