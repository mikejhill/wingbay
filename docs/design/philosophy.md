---
type: reference
status: active
authority: normative
criticality: normal
review:
  status: unreviewed
---

# Design Philosophy

WinGBay is for people who keep a Windows PC up to date with WinGet and want to handle many packages at once, safely, from the keyboard.

**Promise:** select the packages, see exactly what will run and why, and run the whole batch with at most one UAC prompt.

## The Problem

WinGet is the right engine, but bulk work with it is slow and noisy:

- `winget upgrade --all` changes everything at once, with no per-package review and no way to leave one out without pinning it.
- Each installer that needs administrator rights shows its own UAC prompt, so a batch of forty upgrades means sitting at the PC for forty prompts.
- Running the terminal as administrator avoids the prompts but runs every installer, and the whole session, elevated, including installers that should run as the user.
- WinGet's text output is hard to script against, and installer text can carry terminal escape sequences.

## Principles

### P1. Safe by Default

Review comes before change: nothing runs until the user has seen every item, its route, and the reason for the route. Removal asks first, with the safe answer focused. Each item runs with the least privilege it needs: user-scope installers run as the user, and only items that need administrator rights go to the elevated route. This rules out "run everything as admin" shortcuts and any action that changes the PC from a list screen.

### P2. One Prompt, Not Forty

A batch that needs administrator rights should cost one UAC prompt, so the user can confirm once and walk away. The optional broker delivers this; without it, WinGBay falls back to the installers' own prompts and says so. This rules out designs that elevate the whole app or keep an elevated process running between runs.

### P3. Keyboard First and Fast

Every action has a key, shown in the footer or in help. The first frame appears at once, the list loads in the background, and filtering keeps up with typing. This rules out mouse-only controls, modal waits without progress, and blocking calls without a timeout.

### P4. Honest Status (No Silent Fallback)

The app says what it knows and what it does not. Items with no elevation data say so on Review. When the broker is unavailable or stops, the run continues with per-item prompts and a visible warning. Failures keep their reasons, and a pending restart is announced. This rules out silent retries on a different route, guessed success, and hidden errors.

### P5. No New Trust

WinGBay uses WinGet's own APIs and Microsoft's signed `winget.exe`; it never downloads or runs installers itself and adds no package source. The elevated part is a small, hash-pinned script that can run only `winget install | upgrade | uninstall --exact --id` for a confirmed plan. This rules out a resident service, an elevated scheduled task, free-form arguments, and any feature that would make the broker a general-purpose elevation tool.

### P6. Scriptable

Everything the interactive view does to packages, the CLI does too, with `--json` output and stable, documented exit codes. Unattended runs must say `--yes`, and uninstalls must say `--confirm-uninstall`, so a script cannot change packages by accident. This rules out TUI-only features and exit codes that change meaning between releases.

## Architecture

Ports and adapters, with the core free of I/O. See [architecture.md](../architecture.md) for the full description and diagram.

| Layer | Modules | Role |
| --- | --- | --- |
| Domain | `wingbay.models` | Packages, installer facts, routes, plans, results, and display-text sanitizing. |
| Core | `wingbay.core` | Ports, router, planner, selection, executor, and the `PackageService` use cases. |
| Adapters | `wingbay.backend.bridge`, `wingbay.backend.fake`, `wingbay.elevation` | WinGet through the PowerShell bridge, the demo world, and the elevated broker. |
| Interfaces | `wingbay.cli`, `wingbay.tui` | The CLI and the Textual interactive view. |
| Composition root | `wingbay.__main__` | Reads settings, wires adapters, and starts the CLI or TUI. |

Main flow: list packages, select, build a frozen plan with a route per item, review, confirm, run each item in order (admin items through the broker when it is ready), and summarize.

## Prior Art

| Tool | What WinGBay takes from it | Why WinGBay is still needed |
| --- | --- | --- |
| WinGet CLI | The engine, the catalog, the exit codes, and the exact-id command shape. | No multi-select review, and one UAC prompt per elevating installer. |
| `winget upgrade --all` | The idea of a one-command batch. | All or nothing; no per-item review or route control. |
| Graphical WinGet front ends | Multi-select lists and batch runs. | Mouse-driven and not scriptable from the same tool; elevation handling varies. |
| Sudo for Windows | Elevating one command from an unelevated terminal. | Elevates arbitrary commands; WinGBay needs a narrower, plan-bound capability (see [ADR-0003](../decisions/0003-use-optional-single-uac-broker-over-per-run-pipe.md)). |
| Keyboard-driven terminal UIs | Footer key hints, filter-as-you-type, and help on `?`. | None manage WinGet. |

## Out of Scope

- Package sources other than those WinGet already has configured, and any package manager other than WinGet.
- Downloading, verifying, or running installers directly, or passing installer overrides and custom arguments.
- A resident service, a scheduled task, or any elevated process that outlives a run.
- Unattended background updates and scheduling. Use the CLI from your own scheduler.
- Managing other users' packages or remote machines.
- A graphical (non-terminal) interface.
