---
type: decision
status: proposed
authority: informative
criticality: normal
review:
  status: unreviewed
extensions:
  decision_makers: []
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0014: Read Pins from the WinGet Pin Store

## Context and Problem Statement

The Pins tab lists every pin with its kind and range, and `p` and `P` add, change, and remove pins. Neither the Microsoft.WinGet.Client module (1.28 has no pin cmdlets) nor the WinGet COM API exposes pins. That leaves two sources for reading them: the `winget pin list` table, or the pin store WinGet keeps per user, `pinning.db` in the App Installer package's LocalState folder. This decision covers `backend/pins.py`.

## Decision Drivers

- The list must show the exact kind (Pinning, Blocking, Gating) and the gated range.
- A change in WinGet must fail visibly, never show wrong pins.
- No free-form arguments reach `winget`; ids, sources, and ranges are validated.
- Pins belong to the user. They never go through the elevated broker.

## Considered Options

1. Parse the `winget pin list` table.
2. Read `pinning.db` read-only, checking its schema version and columns first.
3. Show only the `pinned` flag the module already reports, with no kinds or ranges.

## Decision Outcome

Chosen option: "read `pinning.db`", because it is structured and versioned, while the table is not. The table's columns are padded to their widest value, so they run together when a value fills its column (`Source Pin type` is a single space apart), names may be truncated, and headers are localized.

- The store is opened with SQLite `mode=ro`. WinGBay reads the `pin` table only when `metadata.majorVersion` is `1` and the columns are `package_id`, `source_id`, `type`, and `version`. Otherwise the Pins tab says pins are unavailable and points to `winget pin list`.
- `type` follows `PinType` in WinGet's `Pin.h`: 2 is Pinning, 3 Gating, 4 Blocking, and 1 (pinned by the manifest) shows as Pinning.
- Source identifiers map to names (`winget`, `msstore`); unknown ones are shown as stored.
- Changes run `winget pin add` and `winget pin remove` unelevated with `--exact --id`, the source, and only `--version`, `--blocking`, `--installed`, and `--force` as needed.

### Consequences

- **Good**: Kinds and ranges are exact, whatever the console width or language.
- **Good**: A layout change is detected and reported instead of misread.
- **Bad**: The store's location and schema are WinGet internals; a new major version turns the Pins tab off until WinGBay learns it.
- **Neutral**: Pin changes take effect in WinGet immediately; the lists refresh afterwards to show the new state.

### Confirmation

`tests/unit/test_pins.py` builds synthetic stores and covers each kind, source mapping, an unknown schema, and a corrupt file. The `e2e` CI job pins the installed test package with a range, reads it back from the real store, and unpins it ([ADR-0013](0013-use-jq-as-the-end-to-end-test-package.md)).

## More Information

- **Re-evaluate when**: the module or the COM API gains pin support, or `winget pin list` gains a machine-readable output.
