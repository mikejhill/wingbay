"""Self-upgrade: check and upgrade Wingbay's own install."""

from wingbay.self_upgrade.install import Install, InstallKind
from wingbay.self_upgrade.ports import Terminal
from wingbay.self_upgrade.upgrade import SelfUpgrade

__all__ = ["Install", "InstallKind", "SelfUpgrade", "Terminal"]
