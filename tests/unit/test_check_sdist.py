"""The release check that keeps GNU-style tar headers out of source archives."""

from __future__ import annotations

import io
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_sdist.py"


def check(path: Path, tar_format: int, names: list[str]) -> subprocess.CompletedProcess[str]:
    with tarfile.open(path, "w:gz", format=tar_format) as archive:
        for name in names:
            info = tarfile.TarInfo(name)
            info.size = 700
            archive.addfile(info, io.BytesIO(b"x" * 700))
    return subprocess.run(  # noqa: S603 - this interpreter and a fixed script
        [sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True, check=False
    )


def test_a_pax_archive_passes_with_long_names(tmp_path: Path) -> None:
    done = check(tmp_path / "a.tar.gz", tarfile.PAX_FORMAT, ["a.txt", "long/" + "n" * 200])

    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("name", ["a.txt", "n" * 200])
def test_a_gnu_archive_fails(tmp_path: Path, name: str) -> None:
    done = check(tmp_path / "a.tar.gz", tarfile.GNU_FORMAT, [name])

    assert done.returncode == 1
    assert "not a pax archive" in done.stderr


def test_an_empty_archive_fails(tmp_path: Path) -> None:
    assert check(tmp_path / "a.tar.gz", tarfile.PAX_FORMAT, []).returncode == 1
