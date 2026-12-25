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

# ADR-0026: Spell the Broker Folders "Wingbay"

## Context and Problem Statement

[ADR-0025](0025-write-the-name-wingbay-and-say-what-a-run-accepts.md) changed the written name to "Wingbay" but kept "WinGBay" for the broker's folders under `%ProgramFiles%` and `%ProgramData%`. The old name therefore still showed in the app, the docs, the UAC prompt's details, and File Explorer. The owner wants one spelling everywhere, the folders included. This decision replaces only that part of ADR-0025; the rest of it stands.

## Decision Drivers

- One spelling everywhere a user can see it, on PCs that already have the broker too.
- An installed broker, its allowlist, and its audit log are never lost.
- What the broker accepts and checks does not change.

## Considered Options

- Change the spelling in the code, and let the broker's install correct existing folders.
- Change the spelling in the code only.
- Remove the old folders and install again.

## Decision Outcome

Chosen option: "Change the spelling in the code, and let the broker's install correct existing folders", because it is the only one that changes the name on existing PCs and keeps their files.

- Windows paths ignore case, so both spellings name the same folder. The app finds an installed broker, the broker's own location check passes, and uninstall removes the folder, whichever spelling is on disk.
- Creating a folder that exists keeps its old spelling, so `install-broker.ps1 -Action Install` renames both folders after the broker is in place. `allowlist.json` and `audit.log` stay in them.
- The rename is one `MoveFileW` call. `Directory.Move` refuses a change of capitals only, and a temporary name would leave a moment in which any user could create the `%ProgramData%` folder.
- If Windows refuses the rename because a program holds the folder open, the install still succeeds. The next install tries again.
- The text of `broker.ps1` changes, so its pinned hash does too. An installed broker shows as `Outdated` until `wingbay broker install` runs again (one UAC prompt). Its rules and protocol do not change.
- The old settings folder under `%APPDATA%` is looked up as `Wingbay`, which finds the old one.
- Earlier ADRs get the new spelling, accepted ones included. Only the name in them changes. ADR-0025, this record, and the brand notes keep the old spelling where they describe it.

### Consequences

- Good, because the app, the docs, the UAC prompt, and the folders all show one name.
- Bad, because every PC with the broker needs one more `wingbay broker install`.
- Bad, because the elevated install script has one more step.

### Confirmation

`tests/pester/install-broker.Tests.ps1` renames real folders on Windows, and `tests/unit/test_spelling.py` fails if the old spelling returns to the package.

## Pros and Cons of the Options

### Change the spelling in the code only

- Good, because the install script stays as it is.
- Bad, because existing folders keep the old name.

### Remove the old folders and install again

- Bad, because it deletes the administrator's `allowlist.json` and the audit log, or needs code to carry them over.

## More Information

ADR-0003 (the broker), ADR-0011 (user files), ADR-0025 (the name).
