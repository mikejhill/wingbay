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

# ADR-0044: Read Ahead for Review

## Context and Problem Statement

Enter on the grid opens Review only after Wingbay has built the plan. That takes one `winget show` per queued package for its dependencies ([ADR-0022](0022-plan-dependencies-as-their-own-steps.md)), elevation facts from the bridge, `winget settings export`, and one `winget list` per uninstall. Each starts a process or waits its turn at the bridge, and all of them started at Enter, one kind after another. How can Review open sooner without showing anything out of date? This covers `PackageService.propose()` and the main screen.

## Decision Drivers

- Enter opens Review without a noticeable wait in the usual case.
- Review shows the queue and the PC as they are at Enter.
- Work done before Enter only reads.
- A wrong guess costs little, and quitting never waits for it.

## Considered Options

- Read ahead, keep the reads, and build the plan at Enter.
- Build the whole plan ahead, and show it when the queue has not changed.
- Open Review at once, and fill it in as the reads finish.

## Decision Outcome

Chosen option: "Read ahead, keep the reads, and build the plan at Enter", because the reads are the slow part, and a plan built at Enter cannot be for an older queue.

- After a pause of 0.2 seconds with something selected or queued, a worker calls `PackageService.prepare()`. It covers the queue, plus the likely action of up to 25 selected rows: an update or an install. An uninstall is never guessed, and neither is a package from a source other than `winget`, because reading it accepts that source's agreements. One such worker runs at a time.
- Enter uses what is already read, waits for what is on its way, and reads only the rest.
- Manifests, installed versions, and WinGet's settings are kept for 60 seconds, because other programs can change them. Elevation facts are kept until the next package list, because the bridge answers from that list anyway. This lets Review reuse what the Admin column read.
- A failed read is never kept.
- Every read-only `winget.exe` command runs again, up to four times in all, when it ends with WinGet's internal error (`0x8A150001`). Measured on a PC, about one read in fifteen ended that way while another `winget.exe` ran, and none did alone.
- A refresh and a run forget everything.
- Running programs, the broker, a pending restart, the history, and accepted warnings are read at Enter every time. They are local and fast.
- WinGet's settings are read beside the other reads, so an Enter without a head start is faster too.

### Consequences

- **Good**: Going back from Review and pressing Enter again, or adding one package, reads only what is new.
- **Good**: The CLI and the TUI still share one `propose()`.
- **Bad**: Selecting a package that is never queued can cost a `winget show`.
- **Bad**: For a queued package, `winget show --accept-source-agreements` now runs before Enter instead of after it.
- **Bad**: A WinGet setting changed elsewhere can take up to 60 seconds, or a refresh, to show in Review. It never changes what a run does ([ADR-0018](0018-run-the-broker-with-winget-settings-that-skip-a-check.md)).

### Confirmation

`tests/unit/test_reads.py` counts the slow reads and checks when they are made again. The `test_ux_55` tests press Enter while a read is on its way. `tests/e2e/test_performance.py` measures a prepared plan against the real WinGet.

## Pros and Cons of the Options

### Build the whole plan ahead, and show it when the queue has not changed

- **Good**: Enter does no work at all.
- **Bad**: Any change to the queue wastes all of it, just when the user is fastest.
- **Bad**: The plan would also hold checks that must be current, such as which programs run.

### Open Review at once, and fill it in as the reads finish

- **Good**: There is never a wait before the screen changes.
- **Bad**: Steps, routes, and the prompt count would change while the user reads them, and Enter would have to be refused until they settle.
