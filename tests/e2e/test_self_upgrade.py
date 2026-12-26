"""``wgb self-upgrade`` with the real uv, on real launchers that Windows holds open (ADR-0027).

Two builds of this checkout, 0.0.1 and 99.0.0, go through a uv tool folder and
a bin folder of their own, so an installed Wingbay is not touched.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(sys.platform != "win32", reason="only Windows locks a running launcher"),
]

ROOT = Path(__file__).resolve().parents[2]
OLD, NEW = "0.0.1", "99.0.0"
TIMEOUT = 180


@dataclass(frozen=True)
class Tool:
    """Wingbay ``OLD`` installed by uv, with ``NEW`` ready to be found."""

    prefix: Path
    bin: Path
    env: dict[str, str]

    def wgb(self, *arguments: str) -> subprocess.Popen[str]:
        """Start the installed command, as a shell would."""
        return subprocess.Popen(  # noqa: S603 - the launcher this test installed
            [str(self.bin / "wgb.exe"), *arguments],
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
        )


def uv(*arguments: str, env: dict[str, str], cwd: Path) -> None:
    """Run uv and show its output when it fails."""
    program = shutil.which("uv")
    assert program is not None
    done = subprocess.run(  # noqa: S603 - uv from PATH
        [program, *arguments],
        env=env, cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr


def build(version: str, work: Path, links: Path, env: dict[str, str]) -> None:
    """Build this checkout's wheel as ``version`` into ``links``."""
    source = work / f"source-{version}"
    shutil.copytree(ROOT / "src", source / "src")
    for name in ("README.md", "LICENSE"):
        shutil.copy2(ROOT / name, source)
    lines = (ROOT / "pyproject.toml").read_text(encoding="utf-8").splitlines()
    lines[next(i for i, line in enumerate(lines) if line.startswith("version = "))] = (
        f'version = "{version}"'
    )
    (source / "pyproject.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    uv("build", "--wheel", "--out-dir", str(links), env=env, cwd=source)


@pytest.fixture
def tool(tmp_path: Path) -> Tool:
    links = tmp_path / "links"
    env = {k: v for k, v in os.environ.items() if k not in {"UV_LOCKED", "VIRTUAL_ENV"}}
    env |= {
        "UV_TOOL_DIR": str(tmp_path / "tools"),
        "UV_TOOL_BIN_DIR": str(tmp_path / "bin"),
        "PYTHONUTF8": "1",
    }
    build(OLD, tmp_path, links, env)
    uv(
        "tool", "run", "pip", "download", "--only-binary", ":all:", "-d", str(links),
        "textual>=8.2", env=env, cwd=tmp_path,
    )  # fmt: skip
    # From here uv sees only this folder, so the released Wingbay cannot be picked.
    config = tmp_path / "offline.toml"  # not uv.toml, which the builds would find
    config.write_text(f"no-index = true\nfind-links = ['{links}']\n", encoding="utf-8")
    offline = env | {"UV_CONFIG_FILE": str(config)}
    uv("tool", "install", "wingbay", env=offline, cwd=tmp_path)
    build(NEW, tmp_path, links, env)
    return Tool(tmp_path / "tools" / "wingbay", tmp_path / "bin", offline)


def test_the_command_upgrades_itself_and_returns_when_done(tool: Tool) -> None:
    window = subprocess.Popen(  # noqa: S603 - stands in for another open Wingbay
        [str(tool.prefix / "Scripts" / "python.exe"), "-c", "input()"],
        stdin=subprocess.PIPE,
    )
    try:
        upgrade = tool.wgb("self-upgrade")
        assert upgrade.stdout is not None
        seen: list[str] = []
        for line in upgrade.stdout:
            seen.append(line)
            if line.startswith("Waiting for other Wingbay windows"):
                break
        assert seen[-1].startswith("Waiting"), "".join(seen)
        assert f"({window.pid})" in seen[-1]
        assert "wgb.exe" not in seen[-1], "it must not wait for itself"
        time.sleep(2)
        assert upgrade.poll() is None, "the command returns only when the upgrade is done"
    finally:
        window.communicate(b"\n", timeout=TIMEOUT)

    rest, _ = upgrade.communicate(timeout=TIMEOUT)

    sys.stdout.write("".join(seen) + rest)
    assert upgrade.returncode == 0, rest
    assert f"Wingbay is now {NEW}." in rest
    for name in ("wgb.exe", "wingbay.exe"):
        installed = (tool.bin / name).read_bytes()
        assert installed == (tool.prefix / "Scripts" / name).read_bytes()
    version, _ = tool.wgb("--version").communicate(timeout=TIMEOUT)
    assert version.strip() == f"wingbay {NEW}"
