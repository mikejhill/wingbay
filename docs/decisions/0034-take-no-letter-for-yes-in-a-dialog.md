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

# ADR-0034: Take No Letter for Yes in a Dialog

## Context and Problem Statement

The uninstall confirmation, the first-run notice, the WinGet setting notice, and two broker dialogs took `y` for yes from any focus. Since [ADR-0032](0032-let-every-dialog-button-take-focus.md) every button can be reached with Left, Right, and Tab. The question is whether `y` should still confirm.

## Decision Drivers

- One mistyped key never changes the PC.
- Every dialog behaves the same.

## Considered Options

- Remove `y` from every dialog.
- Remove `y` from the uninstall confirmation only.
- Keep `y`.

## Decision Outcome

Chosen option: "Remove `y` from every dialog", because each of them guards a change to the PC, and a single letter skips the safe default. Going on takes a click on the button, or moving to it and pressing Enter. The buttons no longer show `(y)`.

Keys that only decline (Escape, and `n` in the uninstall confirmation) stay. The Broker Stopped dialog keeps `r` and `o`, which choose how a run that the user already confirmed goes on. The CLI's typed prompts are unchanged. This replaces the part of ADR-0032 that kept `y`.

### Consequences

- **Good**: A letter typed into the wrong window confirms nothing.
- **Bad**: Confirming takes two keys instead of one.

### Confirmation

`test_ux_47_a_mistyped_y_answers_nothing` in `tests/ux/test_ux_contract.py` checks every dialog with buttons except the pin dialog, which never took `y`.

## Pros and Cons of the Options

### Remove `y` from the uninstall confirmation only

- **Good**: It covers the most harmful case.
- **Bad**: `y` would still work in some dialogs and not in others.

### Keep `y`

- **Good**: It is the fastest way to confirm.
- **Bad**: One mistyped key removes packages.
