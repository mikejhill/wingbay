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

# ADR-0003: Use an Optional Single-UAC Elevated Broker Over a Per-Run Pipe

## Context and Problem Statement

A bulk run often includes installers that need administrator rights. Run unelevated, each one shows its own UAC prompt, so a run of many machine-scope upgrades keeps the user at the PC. This decision covers how Wingbay gets administrator rights for the admin-route items of a run: `src/wingbay/broker/`, `src/wingbay/resources/broker.ps1`, and the executor's broker path in `src/wingbay/runs/core/executor.py`.

## Decision Drivers

- A run with any number of admin items costs at most one UAC prompt (P2).
- No elevated code runs outside a run the user confirmed, and nothing elevated persists between runs (P5).
- The elevated part can run only `winget install | upgrade | uninstall --exact --id` for the confirmed items, never an arbitrary command (P1, P5).
- Wingbay works without the elevated part, and says when it falls back (P4).
- No extra software to install beyond WinGet, the module, and Wingbay.

## Considered Options

1. Optional broker: an admin-only-writable, hash-pinned script started once per run with `ShellExecuteEx runas`, talking to the app over a per-run named pipe.
2. Per-item prompts only: let each installer elevate itself.
3. An elevated scheduled task that the app triggers.
4. A Windows service.
5. A sudo tool (Sudo for Windows or similar) wrapping `winget`.

## Decision Outcome

Chosen option: "Optional broker over a per-run pipe", with per-item prompts as the default and the fallback, because it is the only option that meets one prompt per run (driver 1) without an elevated process or trigger that persists between runs (driver 2), while limiting the elevated capability to a frozen, validated plan (driver 3).

### Consequences

- **Good**: One UAC prompt per run with the broker ready; Review shows the expected count (UX-04).
- **Good**: The elevated capability is narrow and auditable: fixed argument shapes, allowlisted sources, each seq at most once, and an audit log in `%ProgramData%\Wingbay\audit.log`.
- **Bad**: A security-sensitive component to maintain: pipe creation, mutual process verification, hash pinning, and a PowerShell script that must match `broker.sha256` (`uv run poe broker-hash`).
- **Bad**: Parent-process verification of an elevated child under real UAC (spike S3) has passed in one real run and still needs a full manual test before 1.0; if it fails on some systems, the broker refuses and runs fall back to per-item prompts.
- **Neutral**: Users opt in with `wingbay broker install`; without it, behavior equals option 2.

### Confirmation

`tests/windows/test_broker_pipe.py` exercises the launcher and the broker over a real pipe through a non-elevated harness. [security.md](../security.md) lists every check and the residual risks.

## Options Detail

### Optional Broker Over a Per-Run Pipe

- **Good**: One prompt per run; nothing elevated between runs.
- **Good**: The broker validates and freezes the plan itself and builds its own argument lists.
- **Bad**: Complex to build and test; relies on Windows process and pipe identity checks.

### Per-Item Prompts Only

- **Good**: No elevated code of Wingbay's own; simplest to trust.
- **Bad**: One prompt per elevating installer, which fails driver 1.

### Elevated Scheduled Task

- **Good**: No prompt per run after setup.
- **Bad**: A standing elevated trigger that any process running as the user may be able to start, which fails driver 2 and widens the attack surface.

### Windows Service

- **Good**: No prompt per run after setup; robust IPC options.
- **Bad**: A resident elevated process, which fails driver 2; more installation and update machinery.

### Sudo Tool

- **Good**: Reuses an existing elevation mechanism.
- **Bad**: Elevates any command line given to it, not a validated plan, which fails driver 3; Sudo for Windows needs a newer Windows build and an opt-in setting, which fails driver 5 on Windows 10.

## More Information

- **Related ADRs**: [ADR-0001](0001-use-windows-powershell-5-1-for-bridge-and-broker.md) (host), [ADR-0004](0004-route-items-by-installer-facts.md) (which items are admin).
- **Re-evaluate when**: spike S3 shows parent verification fails under real UAC, or WinGet gains a supported batch-elevation mode.
