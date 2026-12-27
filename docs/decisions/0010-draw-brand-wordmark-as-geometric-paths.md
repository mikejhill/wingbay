---
type: decision
status: accepted
authority: informative
criticality: low
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0010: Draw the Brand Wordmark as Hand-Drawn Geometric Paths

## Context and Problem Statement

The Wingbay wordmark appears in the README header and in exported rasters, in light and dark variants. The SVG must render identically on GitHub, in browsers, and in the raster export (`uv run poe brand`). This decision covers how the wordmark letters are produced in `docs/brand/`.

## Considered Options

1. Hand-drawn geometric SVG paths for each letter.
2. SVG `<text>` with a named font.
3. Letters from an existing font, converted to outlines.

## Decision Outcome

Chosen option: "hand-drawn geometric paths", because GitHub renders README SVGs as images without web fonts, so `<text>` falls back to whatever font the viewer has, and converted font outlines carry the font's license terms into the repository.

### Consequences

- **Good**: The wordmark renders the same everywhere, with no font dependency and no third-party font license.
- **Good**: The geometry can match the icon's stroke weights and corner radii.
- **Bad**: Changing the lettering means editing paths by hand; there is no way to retype it.

### Confirmation

Brand assets are regenerated with `uv run poe brand`; see [docs/brand/README.md](../brand/README.md).

## More Information

- This record states the choice as requested; the comparison above was not recorded as a formal evaluation when the wordmark was drawn.
