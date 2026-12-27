# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "pillow>=11",
#     "resvg-py>=0.5",
# ]
# ///
"""Regenerate every brand raster in docs/brand/ from the SVG masters.

Usage:
    uv run scripts/build_brand.py           # rebuild all rasters
    uv run poe brand                        # same, through the project task runner

The masters are ``icon.svg``, ``wordmark-light.svg``, and ``wordmark-dark.svg``. Run under a
Python without the inline dependencies (for example ``python scripts/build_brand.py`` in the
project environment), the script re-runs itself through ``uv run`` so uv supplies them.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Self

ROOT = Path(__file__).resolve().parent.parent
BRAND = ROOT / "docs" / "brand"
REEXEC_FLAG = "WINGBAY_BRAND_REEXEC"


class RasterImage(Protocol):
    """The part of a Pillow image this script uses, so no import is needed for typing."""

    def convert(self, mode: str) -> Self:
        """Return a copy in another pixel mode."""
        ...

    def save(self, fp: Path, **options: object) -> None:
        """Write the image to ``fp``."""
        ...


class Dependencies:
    """Load the rendering libraries, or re-run the script through uv to get them."""

    @staticmethod
    def ensure() -> None:
        """Import the inline dependencies, re-executing under ``uv run`` when they are absent."""
        try:
            import PIL  # noqa: F401, PLC0415 - imported only to see whether it is installed
            import resvg_py  # noqa: F401, PLC0415 - imported only to see whether it is installed
        except ImportError:
            uv = shutil.which("uv")
            if uv is None or os.environ.get(REEXEC_FLAG):
                print(
                    "build_brand: needs Pillow and resvg-py; run `uv run scripts/build_brand.py`",
                    file=sys.stderr,
                )
                raise SystemExit(2) from None
            env = {**os.environ, REEXEC_FLAG: "1"}
            command = [uv, "run", "--script", str(Path(__file__).resolve()), *sys.argv[1:]]
            # The command is this script under uv; no untrusted input reaches it.
            completed = subprocess.run(command, env=env, check=False)  # noqa: S603 - a fixed command with no user input
            raise SystemExit(completed.returncode) from None


@dataclass(frozen=True)
class Palette:
    """Colors shared with the app themes; the social preview uses the dark theme."""

    background_dark: str = "#12161C"
    primary_dark: str = "#4FA3E0"
    secondary_dark: str = "#7AC7B7"
    accent_dark: str = "#F2B84B"


class Renderer:
    """Render SVG markup to Pillow images with resvg."""

    @staticmethod
    def render(svg: str, width: int, height: int) -> RasterImage:
        """Return an RGBA Pillow image of ``svg`` scaled to ``width`` x ``height``."""
        import resvg_py  # noqa: PLC0415 - may be absent until the re-run
        from PIL import Image  # noqa: PLC0415 - may be absent until the re-run

        png = resvg_py.svg_to_bytes(svg_string=svg, width=width, height=height)
        return Image.open(io.BytesIO(png)).convert("RGBA")


class SocialPreview:
    """Compose the 1280x640 repository social image from the dark wordmark."""

    WIDTH = 1280
    HEIGHT = 640

    def __init__(self, palette: Palette) -> None:
        self.palette = palette

    @staticmethod
    def _inner(svg: str) -> tuple[str, str]:
        """Return the viewBox and the inner markup of an SVG document."""
        view_box = re.search(r'viewBox="([^"]+)"', svg)
        body = re.search(r"<svg[^>]*>(.*)</svg>", svg, flags=re.DOTALL)
        if view_box is None or body is None:
            raise ValueError("wordmark SVG lacks a viewBox or root element")
        return view_box.group(1), body.group(1)

    def _crate_row(self, y: int) -> str:
        """Return a faint row of crates that echoes the icon along the bottom edge."""
        colors = (self.palette.primary_dark, self.palette.secondary_dark, self.palette.accent_dark)
        size, gap = 40, 24
        count = (self.WIDTH + gap) // (size + gap) + 1
        start = (self.WIDTH - (count * (size + gap) - gap)) // 2
        crates = [
            f'<rect x="{start + index * (size + gap)}" y="{y}" width="{size}" height="{size}" '
            f'rx="5" fill="{colors[index % 3]}" opacity="0.14"/>'
            for index in range(count)
        ]
        return "".join(crates)

    def svg(self, wordmark_dark: str) -> str:
        """Return the social preview as SVG markup."""
        view_box, inner = self._inner(wordmark_dark)
        _, _, vb_width, vb_height = (float(value) for value in view_box.split())
        width = 960
        height = round(width * vb_height / vb_width)
        x = (self.WIDTH - width) // 2
        y = (self.HEIGHT - height) // 2 - 24
        background = self.palette.background_dark
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.WIDTH} {self.HEIGHT}">'
            f'<rect width="{self.WIDTH}" height="{self.HEIGHT}" fill="{background}"/>'
            f"{self._crate_row(56)}{self._crate_row(self.HEIGHT - 96)}"
            f'<svg x="{x}" y="{y}" width="{width}" height="{height}" viewBox="{view_box}">'
            f"{inner}</svg></svg>"
        )


class BrandBuilder:
    """Write every raster export next to its SVG master."""

    ICON_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
    ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
    WORDMARK_SCALE = 2

    def __init__(self, brand_dir: Path, palette: Palette) -> None:
        self.brand_dir = brand_dir
        self.palette = palette

    def _read(self, name: str) -> str:
        """Return the text of a master SVG."""
        return (self.brand_dir / name).read_text(encoding="utf-8")

    def _save(self, image: RasterImage, name: str, **options: object) -> None:
        """Save a Pillow image into the brand folder and report it."""
        image.save(self.brand_dir / name, **options)
        print(f"wrote docs/brand/{name}")

    def build_icons(self) -> None:
        """Export the icon PNGs and the multi-size Windows ICO."""
        icon = self._read("icon.svg")
        images = {size: Renderer.render(icon, size, size) for size in self.ICON_SIZES}
        for size, image in images.items():
            self._save(image, f"icon-{size}.png", optimize=True)
        largest, *rest = (images[size] for size in reversed(self.ICO_SIZES))
        self._save(
            largest,
            "wingbay.ico",
            format="ICO",
            sizes=[(size, size) for size in self.ICO_SIZES],
            append_images=rest,
        )

    def build_wordmarks(self) -> None:
        """Export each wordmark at twice its SVG size."""
        for theme in ("light", "dark"):
            svg = self._read(f"wordmark-{theme}.svg")
            view_box = re.search(r'viewBox="([^"]+)"', svg)
            if view_box is None:
                raise ValueError(f"wordmark-{theme}.svg lacks a viewBox")
            _, _, width, height = (float(value) for value in view_box.group(1).split())
            scale = self.WORDMARK_SCALE
            image = Renderer.render(svg, round(width * scale), round(height * scale))
            self._save(image, f"wordmark-{theme}.png", optimize=True)

    def build_social_preview(self) -> None:
        """Export the 1280x640 social preview."""
        preview = SocialPreview(self.palette)
        svg = preview.svg(self._read("wordmark-dark.svg"))
        image = Renderer.render(svg, preview.WIDTH, preview.HEIGHT).convert("RGB")
        self._save(image, "social-preview.png", optimize=True)

    def build(self) -> None:
        """Regenerate every raster."""
        self.build_icons()
        self.build_wordmarks()
        self.build_social_preview()

    @classmethod
    def main(cls) -> int:
        """Entry point: rebuild all rasters from the masters."""
        Dependencies.ensure()
        cls(BRAND, Palette()).build()
        return 0


if __name__ == "__main__":
    sys.exit(BrandBuilder.main())
