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

# ADR-0033: Pin at Once, and Pick the Kind with Shift+P

## Context and Problem Statement

[ADR-0023](0023-one-pin-key-and-a-filter-per-type.md) gave pins one key, `p`, which always opened a dialog. Most pins are plain Pinning pins, so the dialog asks a question with a usual answer. Separately, a user who selects rows to upgrade, then presses `p` for one package to keep back, pins the batch, because queue keys act on the selection. This decision covers `src/wingbay/tui/model.py` and `src/wingbay/tui/screens/main.py`, and replaces the pin key part of ADR-0023; its filter per type stands.

## Decision Drivers

- The usual pin takes one key, and every kind stays reachable.
- No two keys do the same thing.
- Every queue key chooses its rows by the same rule.

## Considered Options

- `p` pins or unpins at once and `P` opens the options; both act on the selection, or the highlighted row when nothing is selected.
- The same keys, but on the highlighted row alone when it is not selected.
- The same keys, always on the highlighted row alone.
- Keep one key and its dialog.
- Also add a key for each row's default action, so rows are queued without selecting them.

## Decision Outcome

Chosen option: "`p` pins or unpins at once and `P` opens the options; both act on the selection, or the highlighted row when nothing is selected", because the usual pin takes one key and all queue keys keep one rule for their rows.

- `p` queues a Pinning pin, or an unpin when every target is pinned. Pressed again, it dequeues that step.
- When some targets are not pinned, `p` pins those and skips the pinned ones with a note. A pin already queued keeps its kind.
- `P` opens the dialog of ADR-0023. It sets what the dialog says and never dequeues.

### Consequences

- Good, because the usual pin and an unpin each take one key.
- Good, because the pin keys choose their rows as `u`, `i`, and `r` do.
- Bad, because `p` still pins a batch selected for something else, now without a dialog; the message line says how many rows it queued, and nothing runs before Review.

### Confirmation

UX-20 and UX-38 in `docs/design/ux-contract.md`, with their tests.

## Pros and Cons of the Options

### The highlighted row alone when it is not selected

- Good, because one package can be pinned in the middle of selecting others.
- Bad, because the pin keys would choose their rows differently from the other queue keys.

### Always the highlighted row alone

- Bad, because pinning many packages takes one key press each.

### Keep one key and its dialog

- Bad, because the usual pin and an unpin each take a second key.

### A key for each row's default action

- Bad, because on every type it repeats a key that exists: `u` on Upgrades, `i` on Available, and `p` on Pinned. An up-to-date package has no safe default.

## More Information

ADR-0015 (one grid), ADR-0016 (queue), ADR-0023 (pin dialog), UX-20, UX-24, UX-38.
