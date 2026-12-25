---
type: decision
status: accepted
authority: informative
criticality: medium
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0025: Write the Name "Wingbay" and Say What a Run Accepts

## Context and Problem Statement

The name was written "WinGBay": three capitals that mark its origin (WinG(et) plus bay) but that are awkward to type and to read. Separately, Wingbay runs third-party installers, some as administrator, and passes `--accept-package-agreements` and `--accept-source-agreements` to WinGet, yet nothing told a new user that before the first run. This decision covers the display name, the wordmark, and the notice shown before the first run.

## Decision Drivers

- The name stays recognizable, and its origin stays visible.
- Nothing that finds an installed broker or an existing settings file breaks.
- The user learns, before anything runs, that installers are third-party code, that a run accepts license terms for them, that there is no warranty, and that Wingbay is not Microsoft's.
- Scripts that pass `--yes` keep working.
- The wording is plain and claims no legal protection it cannot give.

## Considered Options

- Write "Wingbay", keep the old folder names, and carry the origin in the wordmark's colors.
- Keep "WinGBay".
- Rename everything, folders included.

## Decision Outcome

Chosen option: "Write 'Wingbay' and keep the old folder names", because it fixes the typing problem without touching anything the broker's trust depends on.

- The app title, CLI text, docs, and package metadata say "Wingbay". The command stays `wingbay` (alias `wgb`).
- `%ProgramFiles%\WinGBay` and `%ProgramData%\WinGBay` keep their spelling, as do `broker.ps1` and `install-broker.ps1`. The installed broker's hash and path checks depend on them; Windows paths ignore case anyway.
- The wordmark draws every letter after the "W" in lowercase and keeps the "g" and "b" in the primary color, so the two halves of the name, WinG(et) and bay, still show. README, Help, and `docs/brand/README.md` give the origin in one line.
- Before the first run, the app shows a notice (UX-41): installers are third-party code and some run as administrator; each install and upgrade accepts the package's license terms and its source's agreements; no warranty; back up first; not affiliated with or endorsed by Microsoft. Focus starts on Go Back, and only `y` or a click on I Understand goes on. The answer is kept in `acknowledged.json` as `InstallerNotice`, beside the accepted WinGet settings, and Accepted Warnings in Settings clears it.
- The CLI prints the same notice once on stderr, so JSON output stays clean. The run prompt then accepts it; `--yes` accepts it without one, as it already accepted the run, and the README says so.
- Details show the license link from the package manifest (`LicenseUrl`) next to the license name.
- The README gets a "Risks and Your Responsibility" section with the same points, and links the MIT license for the warranty disclaimer.

### Consequences

- Good, because the name is easy to type and the old install folders keep working.
- Good, because every user sees what a run means before the first one, once.
- Bad, because the old spelling remains in the CHANGELOG, earlier ADRs, and the install folder names.
- Bad, because the notice informs and asks; it is not legal advice and gives no legal protection beyond the MIT license's disclaimer.

### Confirmation

UX-41 in `docs/design/ux-contract.md`, its tests in `tests/ux/test_ux_contract.py`, and the CLI tests in `tests/unit/test_cli.py`.

## Pros and Cons of the Options

### Keep "WinGBay"

- Good, because nothing changes.
- Bad, because the name stays hard to type, which users raised.

### Rename everything, folders included

- Bad, because an installed broker would be lost or need a migration under UAC, for a change Windows paths do not even see.

## More Information

ADR-0003 (the broker), ADR-0018 (risky WinGet settings), ADR-0024 (Settings), UX-41.
