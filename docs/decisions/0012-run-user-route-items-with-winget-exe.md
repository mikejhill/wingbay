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
  supersedes: [ADR-0009]
---

# ADR-0012: Run User-Route Items with winget.exe

## Context and Problem Statement

[ADR-0009](0009-run-user-route-items-through-module-cmdlets.md) ran user-route items through `Install-WinGetPackage`, `Update-WinGetPackage`, and `Uninstall-WinGetPackage` inside the bridge. Two problems showed up in use:

- **CPU.** The bridge kept one core busy for the whole of each install. The cmdlets wait for their operation in `PowerShellCmdlet.Wait` ([`PowerShellCmdlet.cs` line 324 in microsoft/winget-cli](https://github.com/microsoft/winget-cli/blob/794d29b57265de6508aae1fefb41839b7e7a1006/src/PowerShell/CommonFiles/PowerShellCmdlet.cs#L324)). That method loops on `while (!(runningTask.IsCompleted && this.queuedStreams.IsCompleted))` with no sleep or blocking wait, so it spins until the installer finishes.
- **Output.** The cmdlets return only a final result. The Run screen showed "running" and then "done", even for installs that took minutes, with no download, hash check, or installer stage.

This decision covers how `PackageRunner` runs user-route items (`runs/adapters/winget.py`) and the fallback for admin items when the broker is unavailable. Admin items through the broker already run `winget.exe` ([ADR-0003](0003-use-optional-single-uac-broker-over-per-run-pipe.md)).

## Decision Drivers

- An idle or waiting Wingbay process uses about 0% CPU.
- The user sees what WinGet is doing while it does it, at least what `winget upgrade` prints in a console.
- The command that runs is the command Review shows and `C` copies, plus only silent and non-interactive flags.
- Results keep the installer's exit code and the restart-needed state.

## Considered Options

1. Keep the module cmdlets (ADR-0009).
2. Run `winget.exe` from Python with validated arguments and stream its output.
3. Call the COM `PackageManager` install methods from the bridge with progress callbacks.

## Decision Outcome

Chosen option: "`winget.exe` from Python", because it removes the spinning wait, shows WinGet's own output live, and runs the same command a user would copy. The Python relay waits on a queue with a one-second timeout, so it sleeps between lines.

The relay adds what a redirected console lacks:

- WinGet prints no progress bars when its output is redirected, so the relay tails the diagnostic log WinGet writes for the item and shows its errors, warnings, and installer steps. (Corrected 2026-12-08: `--log` only reaches installers that take a log path; WinGet's own log is always `WinGet-<time>.log` in its `DiagOutputDir`, found by its command line.)
- Each phase change (downloading, verified, installer running, finished) shows how long the previous phase took.
- After 15 silent seconds, a heartbeat line names the phase, the time in that phase and in total, and the installer processes WinGet started.
- Output is decoded as UTF-8 when valid and as the ANSI code page otherwise, because WinGet's redirected output is not always UTF-8.

### Consequences

- **Good**: The bridge no longer runs installs; it only lists, searches, and reads facts. Idle CPU is measured by the e2e budgets ([ADR-0013](0013-use-jq-as-the-end-to-end-test-package.md)).
- **Good**: The run log, the item log, and Summary show WinGet's own messages with timestamps and phase timings.
- **Good**: User and admin items run the same program with the same arguments, so their messages read the same.
- **Bad**: Results come from exit codes and printed text instead of structured objects. The installer exit code is parsed from WinGet's "exit code" line; when it is missing, the WinGet code is reported.
- **Neutral**: Upgrades pass no `--scope`, so WinGet keeps the installed scope and still accepts installers that declare none. Installs and uninstalls pass the planned scope.

### Measurements

The `e2e` job measured both paths on a `windows-latest` runner (WinGet 1.11.510) with `jqlang.jq` 1.8.1:

| Path | Wall time | CPU time of Wingbay's process |
| --- | --- | --- |
| Module cmdlets, install and uninstall (PowerShell process) | 2.75 s | 2.70 s |
| `winget.exe` relay, install | 1.97 s | 0.016 s |
| `winget.exe` relay, uninstall | 1.08 s | 0.016 s |
| Idle bridge, 10 s | 10 s | 0.031 s |

The cmdlet process used CPU for 98% of its wall time; the relay uses under 1%. The cmdlet figure includes loading the module, so the spin alone is somewhat less, but it grows with the length of the install.

### Confirmation

`tests/unit/test_winget.py` runs the relay against a fake `winget` that prints WinGet's output and writes a log, and covers decoding, progress thinning, log highlights, phase timings, heartbeats, and exit-code mapping. The `e2e` job installs and removes the test package on a Windows runner within CPU and time budgets.

## More Information

- **Re-evaluate when**: the module's wait no longer spins and the cmdlets stream progress, or WinGet offers machine-readable progress on redirected output.
