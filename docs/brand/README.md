# Wingbay Brand

Wingbay (say "wing bay") is a terminal app for bulk WinGet installs, upgrades,
and uninstalls. The name joins WinGet with a loading bay: the place where many
packages are lined up and moved in one batch. Write it as "Wingbay" in prose and
as `wingbay` (alias `wgb`) for the command and package. Releases before 0.14
wrote it "WinGBay"; the install folders under `%ProgramFiles%` and
`%ProgramData%` keep that spelling, because the installed broker is found there
(ADR-0025).

## Mark

The icon is an open bay (a U-shaped dock) holding three stacked crates: two
packages on the floor and an accent crate on top, the batch the app moves at
once. It is drawn on a 4-unit grid in a 64-unit square, so every edge lands on a
whole pixel at 16x16.

The wordmark is the icon plus the name drawn as monoline geometric strokes
(round caps, stroke width 8). No font is involved. Every letter after the "W"
is lowercase, and the "g" and "b" take the primary color to mark the two halves
of the name, WinG(et) and bay, so the origin stays visible without the hard to
type capitals.

## Assets

| File | Use |
| --- | --- |
| `icon.svg` | Master icon on transparent; source of every icon raster |
| `wordmark-light.svg` | Icon plus name for light surfaces |
| `wordmark-dark.svg` | Icon plus name for dark surfaces |
| `icon-<size>.png` | Transparent icons: 16 to 512 px |
| `wordmark-light.png`, `wordmark-dark.png` | 2x wordmarks, 772x144 |
| `wingbay.ico` | Windows icon, 16 to 256 px frames |
| `social-preview.png` | 1280x640 repository social image, dark theme |

Icon exports come in 16, 24, 32, 48, 64, 128, 256, and 512 px; the ICO holds
every size up to 256 px.

The SVG files are the masters. Every PNG and the ICO are generated; never edit
them by hand. The application loads no brand files at runtime, so no copies live
in the package resources.

## Colors

The palette is the app's Textual themes.

| Role | Light theme | Dark theme | Used for |
| --- | --- | --- | --- |
| Primary | `#1F6FB2` | `#4FA3E0` | Bay, "G" and "B" |
| Secondary | `#2E8B7A` | `#7AC7B7` | Floor crates |
| Accent | `#A86A00` | `#F2B84B` | Top crate |
| Text | `#1B2330` | `#E8EDF3` | Other letters |
| Background | `#F7F8FA` | `#12161C` | Social preview and theme surfaces |

`icon.svg` uses the light-theme colors because each one keeps at least 3:1
contrast on both white (3.9 to 5.3) and `#12161C` (3.4 to 4.4), so the one
master works on any surface. The dark wordmark and the social preview use the
dark-theme colors; the light-theme colors look dim beside light text on a dark
surface. Only colors change between the two wordmarks; the geometry is
identical.

## Design Rules

- Keep the mark to the bay and three crates. Add no text or detail that
  disappears at 16 px.
- Keep shapes on the 4-unit grid of the 64-unit viewBox.
- Use only the palette above, at most three colors in the mark.
- Keep the name as stroked paths; never replace it with a `<text>` element.

## Regenerating

After editing a master SVG, rebuild every raster from the repository root:

```sh
uv run scripts/build_brand.py
```

`uv run poe brand` runs the same script. The script is a PEP 723 script: uv
installs its inline dependencies (Pillow and resvg-py) into a cached
environment, and nothing is installed into the project. Started by a Python that
lacks them, the script re-runs itself through `uv run`.

The social preview is composed by `scripts/build_brand.py` from
`wordmark-dark.svg`. Uploading it is a repository setting: on GitHub, open
Settings, then General, then Social preview.
