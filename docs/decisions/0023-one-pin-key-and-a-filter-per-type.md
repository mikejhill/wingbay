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

# ADR-0023: One Pin Key and a Filter per Type

## Context and Problem Statement

Pins had two keys: `p` to pin or change a pin, and `P` to unpin. Users have to remember which is which, and Shift keys are slower to press. The grid also shared one filter text and one search across every Type filter, so a search typed on Available narrowed Installed, and a late search result could land on whichever type was showing. This decision covers `src/wingbay/tui/model.py`, `src/wingbay/tui/screens/main.py`, and `src/wingbay/tui/screens/pin.py`, and amends the key list of ADR-0015.

## Decision Drivers

- One key per idea: a pin is on or off.
- Changing a pin's kind stays possible and easy to find.
- What one Type filter shows never depends on what was typed on another.
- The queue stays one list across the whole grid (ADR-0016).

## Considered Options

- `p` toggles; on pinned rows it opens the pin dialog on Unpin, with the kinds below it.
- `p` toggles, unpinning pinned rows at once; changing a kind needs another key.
- Keep `p` and `P`.

## Decision Outcome

Chosen option: "`p` toggles, and on pinned rows the dialog starts on Unpin", because one key covers pin, unpin, and change, and the dialog that already explains the kinds is where changing one is found.

- When every target is pinned, `p` opens the dialog with **Unpin** chosen: `p` then `Enter` queues the unpin. Picking a kind queues a pin of that kind instead, which changes the pin; the current kind is marked `(Current)`.
- When some targets are not pinned, `p` pins only those and skips the pinned ones with a note, so one press never pins some rows and unpins others.
- When every target already has the pin or the unpin queued, `p` dequeues it, as every queue key does (UX-24).
- Each Type filter keeps its own filter text and cursor row. Available and All each keep their own search; Installed, Upgrades, and Pinned filter locally and do not search the sources. A search result goes to the type that asked for it. Rows any search keeps (selected, queued, or just dequeued) show on every type that includes them, so the queue is always in view.

### Consequences

- Good, because there is one key to learn, and the change of kind is in the dialog that explains kinds.
- Good, because each type reads the same whatever was typed elsewhere.
- Bad, because unpinning takes `p` and `Enter`, one key more than `P` did.
- Bad, because switching to Available or All with text typed earlier shows that type's earlier results, not a search for what was typed on the other type.

### Confirmation

UX-38 and UX-39 in `docs/design/ux-contract.md`, with their tests in `tests/ux/test_ux_contract.py` and `tests/unit/test_tui_model.py`.

## Pros and Cons of the Options

### `p` unpins pinned rows at once

- Good, because unpinning takes one key.
- Bad, because changing a pin's kind needs another key, or an unpin and a pin queued one after the other.

### Keep `p` and `P`

- Bad, because two keys for one on-off idea, and the Shift key is easy to miss.

## More Information

ADR-0014 (pins), ADR-0015 (one grid), ADR-0016 (run order), UX-20, UX-24, UX-38, UX-39.
