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

# ADR-0032: Let Every Dialog Button Take Focus

## Context and Problem Statement

The uninstall confirmation starts on No, and its Yes button could not take focus, so that no stray Enter or Tab could confirm. Left and Right did nothing in any dialog. A user who tried to move to Yes saw the keys do nothing and took the dialog for broken. The question is how the keyboard should move between a dialog's buttons without making a removal easy to confirm by accident.

## Decision Drivers

- Dialogs work the way other programs' dialogs do.
- One stray key never removes a package.
- Every dialog behaves the same.

## Considered Options

- Let every button take focus, and move between them with Left, Right, and Tab.
- Add Left and Right, but keep Yes out of reach in the uninstall confirmation.
- Keep `y` and a click as the only ways to confirm, and say so in the dialog.

## Decision Outcome

Chosen option: "Let every button take focus, and move between them with Left, Right, and Tab", because the safe default already protects against a stray key: confirming takes a move to Yes and then Enter.

`ButtonDialog` in `src/wingbay/tui/screens/dialog.py` binds Left and Right for every dialog with buttons. They stop at the ends instead of wrapping. Dialogs still start on the same button as before, and `y`, `n`, and Escape keep their meaning. This replaces "only `y` or a click goes on" in [ADR-0024](0024-a-settings-page-that-edits-the-settings-file.md) and [ADR-0025](0025-write-the-name-wingbay-and-say-what-a-run-accepts.md).

### Consequences

- **Good**: The keys a user tries first work, in every dialog.
- **Bad**: Two keys in a row, such as Right then Enter, now confirm an uninstall.

### Confirmation

The `test_ux_47` tests in `tests/ux/test_ux_contract.py` cover every dialog with buttons, and fail when a new one is not covered. `test_ux_03_uninstall_asks_first` checks that Enter and Escape alone remove nothing.

## Pros and Cons of the Options

### Keep Yes out of reach

- **Good**: No sequence of navigation keys confirms.
- **Bad**: With two buttons and one out of reach, Left and Right still do nothing.

### Say so in the dialog

- **Good**: It changes no behavior.
- **Bad**: It explains a surprise instead of removing it.
