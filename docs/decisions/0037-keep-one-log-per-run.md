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

# ADR-0037: Keep One Log per Run

## Context and Problem Statement

Each run folder held `run.log` and one `<seq>-<id>.log` per item. Nearly every item line was in both, but neither was complete: the route, the winget command, the exit code's meaning, and the paths of other logs were only in the item logs, and the order of the run was only in `run.log`. Reading or sharing one run took several files. Does anything need the split?

## Decision Drivers

- One file tells the whole story of a run.
- The Log and History screens still show one item at a time.
- History entries from older versions still open their logs.

## Considered Options

- One `run.log`, with each line marked with its item's number.
- Keep both, and repeat the missing details in `run.log`.
- Also merge WinGet's and the installers' logs into `run.log`.

## Decision Outcome

Chosen option: "One `run.log`, with each line marked with its item's number", because items run one after another and only the Log and History screens read an item log, and they can pick out the item's lines.

- Every item line is `HH:MM:SS [seq] text`. Text that spans lines gets the mark on each one.
- The Log and History screens, `item_logs`, and the CLI's `log` field use `run.log`. The screens show only the item's lines.
- A history entry records its `seq`. An entry without one comes from an older version, and its whole log file is shown.
- Harmless WinGet diagnostics, which only the item log kept, go to `run.log`. They stay off the screen.
- Logs that other programs write stay separate: an installer's log, which the installer itself opens, and WinGet's diagnostic log. `run.log` names both.

### Consequences

- **Good**: One file to read, search, or share, with nothing written twice.
- **Good**: An item that was skipped before it started now has its reason in the same form as the others.
- **Bad**: `run.log` is longer, and reading one item outside Wingbay means searching for its `[seq]`.
- **Bad**: A script that reads the CLI's `log` field now gets the whole run.

### Confirmation

`tests/unit/test_journal.py` checks that a run writes one file and that each item's lines read back alone. `tests/unit/test_log_screen.py` and `test_ux_34_enter_opens_a_kept_log` cover the screens.

## Pros and Cons of the Options

### Keep both, and repeat the missing details in `run.log`

- **Good**: Each item also has a file of its own.
- **Bad**: Everything is written twice, and the folder still raises the question of which file to read.

### Also merge WinGet's and the installers' logs into `run.log`

- **Good**: Nothing is left outside the one file.
- **Bad**: These logs run to thousands of lines and would bury Wingbay's own, and installers need a file of their own to write to while they run.
