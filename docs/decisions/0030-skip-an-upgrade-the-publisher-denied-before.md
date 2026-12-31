---
type: decision
status: accepted
authority: informative
criticality: normal
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0030: Skip an Upgrade the Publisher Denied Before

## Context and Problem Statement

A WinGet manifest can deny upgrades (`UpgradeBehavior: deny`). WinGet still lists the update, and refuses it with `0x8A150114` only when it runs, so the same step fails in every run that selects all updates. Neither `winget show` nor WinGet's COM API reports the setting beforehand (checked with WinGet 1.30). The question is whether Wingbay should remember the refusal.

## Decision Drivers

- A step known to fail should not run, and Review should say so.
- A wrong memory must correct itself: a later manifest may allow upgrades.
- Wingbay does not download manifests from the winget-pkgs repository.

## Considered Options

- Skip the refused version, and run newer ones with a note.
- Skip every version of the package until the user clears the memory.
- Remember nothing, and only suggest a pin after each failure.

## Decision Outcome

Chosen option: "Skip the refused version, and run newer ones with a note", because it stops the repeat failure and needs no new file, setting, or way to clear it. The refusal is read from the history ([ADR-0019](0019-keep-a-history-of-changes-in-the-state-folder.md)): the last `0x8A150114` for a package counts until a later step on it succeeds.

### Consequences

- **Good**: Selecting all updates no longer fails twice on the same version.
- **Good**: A manifest that starts to allow upgrades is noticed at its next version.
- **Bad**: A manifest corrected without a new version stays skipped in Wingbay; the plain `winget` command still works.
- **Bad**: A package that always denies upgrades fails once for each new version, unless it is pinned. The attempt takes about a second and changes nothing.
- **Bad**: Trimming or deleting the history forgets the refusal.

### Confirmation

`tests/unit/test_run_aftermath.py` covers the skip, the note, and what clears the memory.
