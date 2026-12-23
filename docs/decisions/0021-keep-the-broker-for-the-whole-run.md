---
type: decision
status: accepted
authority: informative
criticality: high
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0021: Keep the Broker for the Whole Run, and Recover When It Stops

## Context and Problem Statement

The broker refused to wait more than 120 seconds for any message. In a mixed plan, user-route items run between admin items without the broker, so a long user item (one took 150 seconds) let the broker time out and exit. The next admin item failed at once with "Broker error: idle timeout" before anything ran. Every later admin item then ran unelevated with no question asked: one installer's UAC prompt was cancelled (exit -5), and a per-machine MSI uninstall failed with Windows Installer error 1730 (it needs administrator rights). In a second run, three admin items failed with 1618 because an MSI started by an interrupted step in the first run was still running, and a Git for Windows upgrade failed because Git Bash processes were open; WinGBay showed only the exit codes. This decision covers `src/wingbay/resources/broker.ps1`, `src/wingbay/core/executor.py`, `src/wingbay/elevation/launcher.py`, `src/wingbay/relay.py`, and `src/wingbay/backend/msi.py`.

## Decision Drivers

- One UAC prompt per run, as promised, whatever the user items in between take.
- The broker accepts no more than before: a frozen plan, each seq once, the same allowlist.
- An admin item never runs unelevated unless the user chose that.
- An item that may have started is never run again automatically.
- A failure says why in the installer's own words when its log says.

## Considered Options

- No idle limit once the plan is accepted; liveness from the parent and the pipe.
- A keep-alive message from the app every minute.
- A longer idle limit.

## Decision Outcome

Chosen option: "No idle limit once the plan is accepted", because the broker already checks every 500 ms whether its parent exited, and reads end when the parent closes the pipe; those are the signals that matter. A keep-alive adds a message type the broker must accept, and a longer limit only moves the failure.

- The broker waits at most `PlanSeconds` (120) for its plan; after accepting it, it waits for the next run request without a limit. The residual risk: an app that hangs without exiting keeps the elevated broker waiting, holding only the plan the user already approved.
- The app tells a lost broker apart by when it was lost. Lost before the broker said anything about the item: nothing ran, so the item is not marked failed. Lost after: the item fails and is never run again.
- Before the next admin item the broker would have run, the app asks: restart the broker (one UAC prompt) for only the admin items that have not run, prompt for each, or stop. The TUI shows a "Broker Stopped" dialog (Escape stops); the CLI asks at a terminal and stops without one. A declined restart asks again.
- Before each step, the app waits while Windows Installer's `Global\_MSIExecute` mutex exists and says so; `s` skips the waiting step, `c` stops the run. A user-route step that still ends with 1618 (nothing ran) waits and runs again, at most twice. A brokered step is not retried, because the broker runs each seq once; its result says to run it again. Retrying it through the broker would widen what the broker accepts, which needs the owner's agreement first.
- A failed step's message adds the installer's reason from its log: Inno Setup's suppressed message boxes (with the processes that must close) and Windows Installer's numbered errors and Restart Manager's files in use. For broker steps, the app copies WinGet's installer log from `%TEMP%\WinGet\defaultState` into the run folder.
- Exit codes from `0xFFFF0000` up read as signed (`-5 (0xFFFFFFFB)`), and the uninstall phase's own code shows beside `0x8A150030`.

### Consequences

- Good, because a long user item no longer costs the run its broker.
- Good, because a lost broker never turns into silent unelevated runs.
- Bad, because a hung app keeps an elevated broker waiting until the app exits.
- Bad, because users must run `wingbay broker install` once to get the new broker.

### Confirmation

Pester covers the plan limit and the unlimited run wait with an injected clock. `tests/unit/test_executor.py` covers a mixed plan with a user item longer than the old limit, loss before and during an item, a restart that keeps only unrun admin seqs, one by one, stop, a declined restart, the installer gate, and bounded 1618 retries. `tests/unit/test_installer_logs.py` covers the log readers and signed codes; `tests/ux/test_ux_contract.py` covers the dialog.

## Pros and Cons of the Options

### A keep-alive message from the app

- Good, because a hung app would let the broker exit.
- Bad, because the broker would accept a new message type, and a busy app thread could still miss a beat.

### A longer idle limit

- Bad, because some installers take longer than any fixed limit.

## More Information

ADR-0003 (the broker), ADR-0016 (run order), UX-14 (the broker dialogs).
