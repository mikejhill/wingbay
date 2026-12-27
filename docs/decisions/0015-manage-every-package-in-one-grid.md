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

# ADR-0015: Manage Every Package in One Grid

## Context and Problem Statement

The main screen had four tabs, each a separate list tied to one action: Updates (upgrade), Installed (uninstall), Search (install), and Pins. Bulk work across them meant switching tabs, keeping a selection per tab in mind, and learning that the same package showed up on up to three lists with different keys. Pinning was split too: `p` on Updates or Installed, and a separate table for changing and removing pins. The user asked for bulk management of every package in a single grid, with a Type filter and a text filter, where any action can be taken on a row as its state allows. This decision covers `src/wingbay/tui/screens/main.py` and `src/wingbay/tui/model.py`; the planner, executor, and broker are unchanged.

## Decision Drivers

- One selection across every package, so a mixed batch is one Review.
- Each row says what it is (its state), and the action keys work on the rows that state allows.
- Never list or download the whole catalog: a WinGet search is the only way to find packages that are not installed.
- Nothing runs before Review (UX-02), and an action on a mixed selection says which rows it skips before anything is confirmed.
- The grid stays fast at 300 rows (UX-10) and keeps the column sizing of UX-21.

## Considered Options

1. One grid with a Type filter and a text filter; Not Installed rows come from a search on the filter text.
2. Keep the per-action tabs and add a combined "All" tab.
3. One grid with an action-first flow: pick Upgrade, Install, or Uninstall, then pick packages from a list filtered to that action.

## Decision Outcome

Chosen option: "one grid with a Type filter and a text filter", because it is the only option that gives one selection across every package while keeping each row's state visible, and it removes the duplicated lists instead of adding a fifth.

- **Rows.** Installed packages (with pins marked and hidden updates shown, as [ADR-0014](0014-read-pins-from-the-winget-pin-store.md) reads them), then pins whose package is no longer installed, then search results that are not installed. A package appears once.
- **State column.** `Pinned` and `Unknown Version` win over `Upgrade Available`, so the reason bulk selection skips a row is always visible; the Available column still shows a pinned package's update. Other rows say `Installed` or `Not Installed`.
- **Type filter order.** All, Upgrades, Installed, Pinned, Not Installed (now Available): from the widest view to the narrowest installed subsets, then the rows that need a search. All is the default. The filter is a row of tabs, each with its row count, picked with `1` to `5` or cycled with Tab and Shift+Tab. Not Installed shows no count until a search has run.
- **Search on the filter.** The text filter narrows rows by name or ID as the user types. When it is not empty, the same text is searched in the sources once typing pauses (0.6 s) or at once on Enter. An empty filter clears the results. Results from the current search are shown even when WinGet matched a moniker or tag, and selected results survive a new search.
- **Actions by state.** Enter upgrades or installs each selected row as its state allows and never uninstalls; `u` upgrades, `+` (or Insert) installs, `-` (or Delete) uninstalls, `p` pins, `P` unpins. A Pinning pin allows an explicit upgrade; Blocking and Gating pins refuse it and name the unpin key. Each row of a mixed selection runs only the chosen action it fits, Review or the pin dialog names the rows it skips and why, and when no row fits a note says why and nothing opens.
- **Admin column.** It shows the privilege of the row's main action: upgrade with an update, install when not installed, otherwise uninstall.

### Consequences

- **Good**: One selection, one Review, and one place for pins; the duplicated Updates, Installed, Search, and Pins tables are gone.
- **Good**: The State column and skip notes make the rules visible instead of being implied by which tab a row was on.
- **Bad**: Uninstall is no longer the only action on a list that holds installed packages, so it moves from Enter to its own key; the red confirmation (UX-03) still guards it.
- **Bad**: The Pins table's Kind and Range columns are gone; the status line shows a highlighted pin's kind and range, and `p` starts from the current pin.
- **Neutral**: Typing in the filter now also starts a source search after a pause. Each search is one read-only WinGet query; a newer query replaces an older one, and late results for an old query are dropped.

### Confirmation

`tests/unit/test_tui_model.py` covers row states, the Type filter order, search merging, and the skip rules. The UX contract tests UX-01, UX-05, UX-19, UX-20, and UX-23 to UX-25 drive the grid through Pilot, and the snapshot tests cover the grid, Upgrades, Pinned, and search results in every theme.

## Later Changes

[ADR-0016](0016-queue-changes-and-run-them-in-a-fixed-order.md) and the round of changes with it revised parts of this decision; the one-grid design stands.

- **Actions queue.** Action keys no longer open Review: `u`, `i`, `r`, `p`, and `P` queue an upgrade, install, uninstall, pin, or unpin for the selected rows (or the highlighted one), a Queue column shows each row's queued steps, and Enter opens Review for the whole queue in the run order of ADR-0016. Enter no longer upgrades or installs by itself. The `+`, `-`, Insert, and Delete keys are gone, and so is invert (`i` now installs); pins change through Review instead of at once, so the unpin confirmation dialog is gone.
- **Type filter at the bottom.** The filter is a bar under the grid that names each filter's key and count (`1 All (301)  2 Upgrades (39) …`), instead of a row of tabs above it. Not Installed is renamed Available, as a filter and as a State value, and All lists Available rows too.
- **Stale pins.** A pin whose package is not installed has its own State, `Pin Only`, shows under All and Pinned but not Installed, has a blank Admin cell, and takes only an unpin.
- **Details and versions.** A detail area under the grid shows the highlighted package's description, publisher, homepage, and license, read in the background once the cursor rests. Search rows appear before their versions; the Available column fills in from a background read, and a slower search of network sources adds its rows after the local ones.
- **Installed first; Available and All need a filter.** The types are Installed (the default), Upgrades, Pinned, Available, and All. When All opened first and listed installed packages plus whatever a search had found, users could not tell it from Installed or Available. Available and All now list nothing without filter text except queued rows, with a prompt above the grid that says so, and a dequeued row that does not match stays until the user changes the type or filter text or opens another screen, so a slip can be undone. Version 0.6.0 called Available New; with these changes the original name reads best.
- **Two lines under the grid.** The two-line detail area, filter bar, and status line became one package line and one bar. The package line carries pin and unknown-version hints, so they no longer hide the selection and queue counts at the right end of the bar; publisher, homepage, and license moved to a details dialog (`d`), and the broker state to Review.
- **Arrow and vim keys.** On the grid, Left and Right switch the type, since the rows have no cell cursor to move, and `j` and `k` move down and up. Shift+Left and Shift+Right scroll a grid wider than the terminal, which Left and Right did before.

## More Information

- Alternative 2 was rejected because it keeps three selections and three copies of most rows, and an "All" tab would still need per-row actions, which is option 1 with extra tabs.
- Alternative 3 was rejected because a mixed batch (upgrade some, uninstall others) would need two passes, and a row's state would still need showing to explain why it is missing from an action's list.
- **Re-evaluate when**: WinGet gains a fast, local catalog index that makes listing every available package feasible, or users need more than one search's results at once.
