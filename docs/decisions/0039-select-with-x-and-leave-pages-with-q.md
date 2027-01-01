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

# ADR-0039: Select with X, Dequeue with Z, and Leave Pages with Q

## Context and Problem Statement

`Space` selected a row, and `x` or `Backspace` dequeued its steps. Selecting is the most frequent key on the grid, and `Space` is awkward beside `j` and `k`. Since [ADR-0035](0035-quit-only-with-ctrl-c-twice.md), `q` does nothing, although it is the usual key for leaving a page such as Summary. The question is which keys select, dequeue, and leave a page.

## Decision Drivers

- Selecting and dequeuing are one key each, reachable with one hand while the other scrolls with `j` and `k`.
- No two keys do the same thing, except where the user asked for it.
- `q` never loses the queue, clears text, answers a question, or quits.

## Considered Options

- For dequeuing, once `x` selects: `z`, `Backspace` alone, or `c`.
- For `q`: leave any page opened over the grid, or stand in for Escape everywhere.

## Decision Outcome

Chosen options: "`z`", because it sits beside `x`, was free, and recalls undo (`Ctrl+Z`); and "leave any page opened over the grid", because it cannot do anything else by surprise.

- `x` selects or deselects on the grid, and chooses versions in the uninstall confirmation. `Space` and `Backspace` are no longer shortcuts. The pin dialog's list of kinds keeps `Space`, the control's own key, since Enter queues there.
- `q` leaves Review, Summary, Log, History, Settings, Details, and Help. Review keeps the queue.
- Escape keeps its other jobs alone: clearing a filter, answering a dialog, restoring a maximized log, and dismissing a problem. On History, `q` leaves at once even when a filter is set. In a text box, `q` is typed.
- `q` does nothing on the grid or during a run. This replaces the part of ADR-0035 that kept `q` from closing Help.

### Consequences

- **Good**: The left hand selects and dequeues while the right hand scrolls.
- **Good**: `q` pressed once too often lands on the grid and stops there.
- **Bad**: `x` changed its meaning, so a user of earlier versions selects a row when they meant to dequeue it. Nothing is lost, and the mark shows it.
- **Bad**: `q` repeats Escape on those pages, a deliberate exception to one key per action.

### Confirmation

UX-06, UX-26, UX-49, and UX-50 in `docs/design/ux-contract.md`, with their tests.

## Pros and Cons of the Options

### `Backspace` alone

- **Good**: It already worked and suggests erasing.
- **Bad**: It is far from `j`, `k`, and `x`.

### `c`

- **Good**: It reads as cancel, as it does during a run.
- **Bad**: It copies the WinGet command on the grid and on three other pages.

### `q` stands in for Escape everywhere

- **Bad**: It would clear filters and answer dialogs, which is more than leaving a page.
