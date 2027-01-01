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

# ADR-0039: Confirm Actions on Pinned Packages When Queued

## Context and Problem Statement

A pin says "leave this package alone", yet `u` queued an upgrade of a package with a Pinning pin without a word, and `r` an uninstall of any pinned package. Changing a pinned package should need confirmation. The question is when to ask, and how often.

## Decision Drivers

- A pin is never overridden by accident.
- A question comes while the user still has the package in mind.
- One key press asks at most one question.

## Considered Options

- Ask when the action is queued, once for the whole selection.
- Ask when the queue runs.
- Refuse the action until an unpin is queued, as Blocking and Gating pins do for upgrades.

## Decision Outcome

Chosen option: "Ask when the action is queued, once for the whole selection", because the answer then belongs to the key just pressed, and a long queue raises no surprise at the end.

- Upgrade and uninstall ask. Pin, unpin, and dequeue do not: they manage the pin or undo a change.
- A queued unpin counts as the answer, so an action on that package does not ask. In return, dequeuing the unpin, or replacing it with a pin, also dequeues that action.
- In a mixed selection, the first button skips the pinned packages and queues the rest. Escape queues nothing and keeps the selection.
- Packages the action does not fit are not asked about; the note names them, as before.

### Consequences

- **Good**: No queue key overrides a pin unasked, and Review stays as it is.
- **Bad**: Uninstalling a pinned package asks twice, here about the pin and before the run about the removal.
- **Bad**: A package pinned outside Wingbay after its upgrade was queued is not asked about again.

### Confirmation

UX-50 in `docs/design/ux-contract.md`, with its tests.

## Pros and Cons of the Options

### Ask when the queue runs

- **Good**: One question covers the whole queue.
- **Bad**: It comes long after the choice, and declining means going back to find the packages.

### Refuse the action until an unpin is queued

- **Good**: It needs no dialog.
- **Bad**: The pin is lost, so keeping it takes a third step to pin the package again.

## More Information

ADR-0016 (queue), ADR-0033 (pin keys), ADR-0034 (no letter for yes), UX-05, UX-24, UX-50.
