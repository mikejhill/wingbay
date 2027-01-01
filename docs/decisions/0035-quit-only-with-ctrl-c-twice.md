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

# ADR-0035: Quit Only with Ctrl+C Twice

## Context and Problem Statement

Three keys quit Wingbay: `q`, `Ctrl+C` twice, and `Ctrl+Q`, which Textual binds by default and which worked even during a run. A mistyped `q` closes the app and loses the queue. The question is which keys should quit.

## Decision Drivers

- One mistyped key never loses the queue.
- No two keys do the same thing.

## Considered Options

- Quit only with `Ctrl+C` twice within two seconds.
- Keep `q`, and ask first when changes are queued.
- Keep `q` and `Ctrl+Q`.

## Decision Outcome

Chosen option: "Quit only with `Ctrl+C` twice within two seconds", because it already works on every screen, in dialogs, and during a run, and takes two presses. The app drops Textual's default app keys. Help (`?`) lists the keys, and the first `Ctrl+C` says to press it again. `q` no longer closes Help either; Escape does.

### Consequences

- **Good**: No single key ends the app or loses the queue.
- **Bad**: Users who expect `q` to quit have to press `Ctrl+C` or open Help, since the footer does not show it.

### Confirmation

`test_ux_06_no_single_key_quits` and `test_ux_06_ctrl_c_twice_quits_even_during_a_run` in `tests/ux/test_ux_contract.py`.

## Pros and Cons of the Options

### Keep `q`, and ask first when changes are queued

- **Good**: `q` is the usual key in terminal apps.
- **Bad**: It adds a dialog and a second way to quit.

### Keep `q` and `Ctrl+Q`

- **Bad**: One mistyped key loses the queue.
