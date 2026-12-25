"""The self-upgrade helper in real Windows PowerShell, with a stand-in for uv (ADR-0020).

Nothing is installed or upgraded: the tool folder, the launchers, and uv are
synthetic files in a temporary folder.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import venv
from dataclasses import dataclass
from pathlib import Path

import pytest

from wingbay.backend.install import REPAIR, Install, SelfUpgrade

pytestmark = [
    pytest.mark.windows,
    pytest.mark.skipif(sys.platform != "win32", reason="the helper needs Windows PowerShell"),
]

LAUNCHER = "@echo Installed\r\n"


@dataclass(frozen=True)
class Helper:
    """A synthetic uv tool install, and the helper run against it."""

    prefix: Path
    launcher: Path
    uv: Path

    def run(self) -> subprocess.CompletedProcess[str]:
        """Run the helper as if PowerShell 7 had started Wingbay; answer its prompt with n."""
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            pytest.skip("PowerShell 7 is not installed")
        # PowerShell 7 puts its own modules first, and Wingbay passes the variable on.
        modules = [str(Path(pwsh).resolve().parent / "Modules"), os.environ.get("PSMODULEPATH", "")]
        upgrade = SelfUpgrade(Install(self.prefix), "1.0.0")
        return subprocess.run(  # noqa: S603 - in-box PowerShell and the packaged helper
            upgrade.command(str(self.uv), "2.0.0", [str(self.launcher)]),
            env={**os.environ, "PSMODULEPATH": os.pathsep.join(modules)},
            input="n\n",
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


@pytest.fixture
def helper(tmp_path: Path) -> Helper:
    """An intact install of version 2.0.0 whose uv does nothing and succeeds."""
    prefix = tmp_path / "tools" / "wingbay"
    venv.create(prefix, with_pip=False)
    metadata = prefix / "Lib" / "site-packages" / "wingbay-2.0.0.dist-info" / "METADATA"
    metadata.parent.mkdir(parents=True)
    metadata.write_text("Metadata-Version: 2.1\nName: wingbay\nVersion: 2.0.0\n", encoding="utf-8")

    launcher = tmp_path / "bin" / "wgb.cmd"
    launcher.parent.mkdir()
    for path in (launcher, prefix / "Scripts" / launcher.name):
        path.write_text(LAUNCHER, encoding="utf-8", newline="")
    uv = tmp_path / "uv.cmd"
    uv.write_text("@exit /b 0\r\n", encoding="utf-8", newline="")
    return Helper(prefix, launcher, uv)


def test_the_helper_finishes_when_powershell_7_started_wingbay(helper: Helper) -> None:
    result = helper.run()

    assert "The upgrade stopped" not in result.stdout
    assert "Wingbay is now 2.0.0." in result.stdout
    assert result.returncode == 0


def test_the_helper_reports_a_launcher_that_stays_stale(helper: Helper) -> None:
    helper.launcher.write_text("@echo Stale\r\n", encoding="utf-8", newline="")

    result = helper.run()

    assert "wgb.cmd in " in result.stdout
    assert "does not match the tool's copy." in result.stdout
    assert f"Repairing with: {REPAIR}" in result.stdout
    assert "The upgrade did not finish. Wingbay is at 2.0.0." in result.stdout
    assert result.returncode == 1
