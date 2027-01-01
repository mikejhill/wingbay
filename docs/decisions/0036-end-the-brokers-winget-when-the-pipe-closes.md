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

# ADR-0036: End the Broker's WinGet When the Pipe Closes

## Context and Problem Statement

`Ctrl+C` during a run ends the current `winget.exe` and skips the rest (UX-06). That held only for steps that run as the user. For a step the broker runs, the app stopped waiting and closed the pipe, but the elevated `winget.exe` went on: an upgrade interrupted while WinGet was still preparing its dependencies was installed anyway. An unelevated process cannot end an elevated one, so only the broker can. This decision covers `src/wingbay/resources/broker.ps1` and `src/wingbay/broker/adapters/launcher.py`.

## Decision Drivers

- `Ctrl+C` does the same on both routes.
- The broker accepts no more than before.
- An installer that has started is never killed, since ending one part-way can break the program.
- The result says truthfully whether something may still finish.

## Considered Options

- Closing the pipe ends the broker's current `winget.exe`.
- A `cancel` message from the app.
- Keep the elevated `winget.exe` running and say so more clearly.

## Decision Outcome

Chosen option: "Closing the pipe ends the broker's current `winget.exe`", because the broker already treats a closed pipe as the end of the run, so nothing new is accepted.

- When a send fails because the pipe is closed, the broker ends the `winget.exe` it started, records `stopped` in the audit log, and exits with code 5. It ends only that process, never an installer WinGet started.
- While WinGet is silent, the broker sends its progress note every 500 ms instead of every 2 seconds, so the app and the broker each notice an interrupt within about half a second.
- The app closes the pipe and waits for the broker to exit. Code 5 gives the same result text as a user-route step; any other ending says WinGet may still finish.
- The Run screen's worker outlives the app after a second `Ctrl+C`, so it records the step's result in the run log and the history.
- In the CLI, the first `Ctrl+C` ends the current command the same way and the run still prints its summary, with exit code 130; the second quits at once.

### Consequences

- **Good**: An interrupted administrator step stops before its installer starts.
- **Bad**: If Wingbay itself is closed or crashes during an administrator step, that step's `winget.exe` ends too, where it used to go on.
- **Bad**: The broker script changed, so each PC needs one broker update (`wingbay broker install`, which `wgb self-upgrade` offers).

### Confirmation

`tests/windows/test_broker_pipe.py` interrupts a waiting command over a real pipe and checks the broker's exit code. Pester covers the closed pipe and the ended process. `tests/unit/test_launcher.py` covers each ending the app can see, and `tests/ux/test_ux_contract.py` covers quitting during a run.

## Pros and Cons of the Options

### A `cancel` message from the app

- **Good**: The broker could go on to run later steps.
- **Bad**: It widens what the broker accepts, and nothing runs after an interrupt anyway.

### Keep the elevated `winget.exe` running

- **Good**: No broker change.
- **Bad**: `Ctrl+C` does not do what it says.

## More Information

ADR-0003 (the broker), ADR-0021 (when the broker exits), UX-06.
